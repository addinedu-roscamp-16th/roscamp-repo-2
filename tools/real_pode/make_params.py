#!/usr/bin/env python3
"""실물 Pode용 Nav2 설정 사본을 속도 S로 만든다. ROS 없이 돈다.

    python3 make_params.py --speed 0.12 --out params

앞으로 가는 컨트롤러의 desired_linear_vel을 S로 바꾼다.
고정 경로 컨트롤러 셋의 충돌 검사는 기본으로 끈다(--fixed-line-check로 켬).
시연 묶음(12-14, 모두 기본 꺼짐. 안 주면 지금과 바이트까지 같다):
--nav-ctl a3g는 pode_nav_config/params/nav_ctl_blocks.yaml의 A3g 블록을, a3h1은 A3g · A3h1 두 블록을
controller 목록 끝에 더한다(rpp는 지금 그대로). tb는 A3g · TB(감속 회전 20° 2제곱) 두 블록을 더한다.
Nav2 goal을 어느 블록으로 모는지는 launch 인자 goal_controller다(start.sh가 a3g · a3h1은 A3g로, tb는 TB로 준다.
a3h1 칸은 controller 선택 토픽으로 A3h1로, tb 칸은 같은 토픽으로 A3g로 되돌린다).
--planner smac2d는 전역 계획기 GridBased를 Smac 2D로 바꾼다(navfn은 지금 그대로).
--local-inflation F,R은 local costmap inflation_layer의 cost_scaling_factor · inflation_radius만 덮는다.
--amcl-alpha V는 AMCL의 바퀴 믿음 값 alpha1 ~ 4를 V로 바꾼다(alpha5는 그대로).
"""
import argparse
import copy
import json
import math
import re
import sys
from decimal import Decimal
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
NAV2_NAME = "nav2_params.yaml"
AVOID_NAME = "avoidance.yaml"
NAV2_REL = Path("pode") / "pode_nav_config" / "params" / NAV2_NAME
AVOID_REL = Path("pode") / "pode_avoidance" / "params" / AVOID_NAME
SPEED_REL = Path("pode") / "pode_nav_config" / "params" / "nav_speed.yaml"
# 저장소 안(PC)과 로봇(~/nav2fleet_ws/src, deploy.sh가 놓는 곳) 순서로 찾는다
SOURCE_ROOTS = (HERE.parents[1], Path.home() / "nav2fleet_ws" / "src")
NAV2_TARGETS = (("controller_server", "ros__parameters", "FollowPath", "desired_linear_vel"),
                ("controller_server", "ros__parameters", "FollowPathThrough",
                 "desired_linear_vel"))
COLLISION_TARGETS = tuple(("controller_server", "ros__parameters", name, "use_collision_detection")
                          for name in ("FollowPath", "FollowPathThrough", "FollowPathReverse"))
AVOID_TARGETS = (("follow_path_goal", "desired_linear_vel"),)
FORWARD = ("FollowPath", "FollowPathThrough")
CTL = ("controller_server", "ros__parameters")
# 숫자 한 항목: 부호, 소수, 지수만 받는다(nan, inf, 1_0은 거절)
MASK_NUMBER = re.compile(r"^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$")


def find_source(rel: Path, given=None) -> Path:
    if given:
        return Path(given)
    for root in SOURCE_ROOTS:
        if (root / rel).is_file():
            return root / rel
    raise FileNotFoundError(f"{rel} not found under {', '.join(map(str, SOURCE_ROOTS))}")


def repo_speed(path=None) -> float:
    text = find_source(SPEED_REL, path).read_text(encoding="utf-8")
    return float(yaml.safe_load(text)["nav_speed_mps"])


MAX_SPEED = repo_speed()


# ---- 속도 확인 ----
def checked_speed(speed) -> float:
    value = float(speed)
    if not math.isfinite(value):
        raise ValueError(f"speed must be a finite number, got {speed!r}")
    # 반올림 전에 범위를 본다(0.25001이 0.25로 빠져나가지 않게)
    if not 0.0 < value <= MAX_SPEED or round(value, 4) <= 0.0:
        raise ValueError(f"speed must be above 0 and at most {MAX_SPEED} m/s, got {speed!r}")
    value = round(value, 4)
    if not 0.0 < value <= MAX_SPEED:
        raise ValueError(f"speed must be above 0 and at most {MAX_SPEED} m/s, got {speed!r}")
    return value


def _text(value: float) -> str:
    out = f"{value:.4f}".rstrip("0")
    return out + "0" if out.endswith(".") else out


# ---- 줄 단위 바꾸기(주석 보존) ----
def replace_values(text: str, targets, value, note=None) -> str:
    """targets 경로의 스칼라 값 줄만 바꾼다. 경로마다 정확히 한 번 바뀌어야 한다."""
    if note is None:
        note = f"make_params.py --speed (저장소 {MAX_SPEED})"
    shown = _text(value) if isinstance(value, float) else str(value).lower()
    lines = text.splitlines(keepends=True)
    stack = []  # (들여쓰기, 키)
    hits = {t: 0 for t in targets}
    for i, line in enumerate(lines):
        body = line.split("#", 1)[0].rstrip()
        stripped = body.lstrip()
        if not stripped or stripped.startswith("-") or ":" not in stripped:
            continue
        indent = len(body) - len(stripped)
        key = stripped.split(":", 1)[0].strip().strip("\"'")
        while stack and stack[-1][0] >= indent:
            stack.pop()
        stack.append((indent, key))
        path = tuple(k for _, k in stack)
        if path in hits:
            end = "\n" if line.endswith("\n") else ""
            lines[i] = " " * indent + f"{key}: {shown}  # {note}{end}"
            hits[path] += 1
    bad = {".".join(t): n for t, n in hits.items() if n != 1}
    if bad:
        raise RuntimeError(f"expected each target once, found {bad}")
    return "".join(lines)


def _set(data: dict, path, value) -> None:
    for key in path[:-1]:
        data = data[key]
    data[path[-1]] = value


def _converted(src: Path, targets, value: float, collision=(), collision_on=False) -> str:
    text = src.read_text(encoding="utf-8")
    out = replace_values(text, targets, value)
    if collision:
        out = replace_values(out, collision, collision_on,
                             f"make_params.py 고정 경로 충돌 검사 {'켬' if collision_on else '끔'}")
    want = copy.deepcopy(yaml.safe_load(text))
    for path in targets:
        _set(want, path, value)
    for path in collision:
        _set(want, path, collision_on)
    if yaml.safe_load(out) != want:
        raise RuntimeError(f"{src}: the copy differs from the source beyond the changed values")
    return out


# ---- 시연 묶음(12-14): Nav2 goal controller · 전역 계획기 · local 팽창 고르기(모두 기본 꺼짐) ----
CTL_BLOCKS_REL = Path("pode") / "pode_nav_config" / "params" / "nav_ctl_blocks.yaml"
A3G = "FollowPathMPPI_G_settle_A3_e_f_g"
A3H1 = "FollowPathMPPI_G_settle_A3_e_f_g_h1"
TB = "FollowPathMPPI_G_settle_A3_e_f_g_tb"  # 감속 회전 20° 2제곱(사용자 12-13 15:40), pode_turn_band가 깔려 있어야
# 더하는 블록. rpp는 지금 그대로(FollowPathGoal)라 없다. a3h1은 A3g와 번갈아 도는 기록 칸이라 둘 다 넣는다.
# tb도 같은 launch에서 A3g로 되돌릴 수 있게 둘 다 넣는다(Nav2 goal은 TB로 시작, start.sh)
NAV_CTLS = {"rpp": (), "a3g": (A3G,), "a3h1": (A3G, A3H1), "tb": (A3G, TB)}
PLANNERS = ("navfn", "smac2d")
PLANNER_ID = "GridBased"  # 행동 트리와 길 유지 노드가 부르는 이름은 그대로 둔다
# Smac 2D: exp/smac2d-2026-12-10 pode/pode_nav_config/launch/pode_nav_params.py의 SMAC2D에서 벌점(cost_travel_multiplier)만
# 2.0 → 4.0으로 바꿨다(NavFn과 같은 세기, 12-17 주문 판 합격 값: results/2026-12-17/planner, exp/planner-order-2026-12-17).
# 막힌 goal 대체점 범위(tolerance)와 모르는 칸(allow_unknown)은 NavFn 값을 이어 받는다(그 브랜치와 같다)
SMAC2D_PLUGIN = "nav2_smac_planner::SmacPlanner2D"
SMAC2D = {
    "downsample_costmap": False,
    "downsampling_factor": 1,
    "cost_travel_multiplier": 4.0,
    "use_final_approach_orientation": False,
    "max_iterations": 1000000,
    "max_on_approach_iterations": 1000,
    "max_planning_time": 2.0,
    "terminal_checking_interval": 5000,
    "smoother": {"max_iterations": 1000, "w_smooth": 0.3, "w_data": 0.2, "tolerance": 1.0e-10,
                 "do_refinement": True, "refinement_num": 2},
}
SMAC2D_KEEP = ("tolerance", "allow_unknown")
LOCAL = ("local_costmap", "local_costmap", "ros__parameters")
LOCAL_INFLATION_TARGETS = (LOCAL + ("inflation_layer", "cost_scaling_factor"),
                           LOCAL + ("inflation_layer", "inflation_radius"))


# 재생으로 재 본 범위(results/2026-12-17/loc_ekf_amcl)만 받는다
AMCL_ALPHA_RANGE = (0.05, 0.4)
AMCL_ALPHA_TARGETS = tuple(("amcl", "ros__parameters", f"alpha{i}") for i in (1, 2, 3, 4))


def checked_amcl_alpha(text):
    """비었으면 None(파일 값), 아니면 AMCL_ALPHA_RANGE 안의 수여야 한다."""
    if text is None or text == "":
        return None
    lo, hi = AMCL_ALPHA_RANGE
    if not MASK_NUMBER.match(str(text)) or not lo <= float(text) <= hi:
        raise ValueError(f"amcl alpha must be a number within {lo} ~ {hi}, got {text!r}")
    return float(text)


def with_amcl_alpha(text: str, value: float) -> str:
    """AMCL alpha1 ~ 4만 바꾼다."""
    out = replace_values(text, AMCL_ALPHA_TARGETS, _number_text(value), "make_params.py --amcl-alpha")
    want = copy.deepcopy(yaml.safe_load(text))
    for target in AMCL_ALPHA_TARGETS:
        _set(want, target, value)
    if yaml.safe_load(out) != want:
        raise RuntimeError("the amcl alpha copy differs beyond alpha1 ~ 4")
    return out


def checked_nav_ctl(name):
    """비었으면 None(지금 그대로), 아니면 NAV_CTLS의 이름이어야 한다."""
    if name is None or name == "":
        return None
    if name not in NAV_CTLS:
        raise ValueError(f"nav ctl must be one of {', '.join(NAV_CTLS)}, got {name!r}")
    return name


def checked_planner(name):
    """비었으면 None(지금 그대로), 아니면 PLANNERS의 이름이어야 한다."""
    if name is None or name == "":
        return None
    if name not in PLANNERS:
        raise ValueError(f"planner must be one of {', '.join(PLANNERS)}, got {name!r}")
    return name


def _segment_distance(a, b) -> float:
    """원점에서 선분 ab까지 거리."""
    (ax, ay), (bx, by) = a, b
    dx, dy = bx - ax, by - ay
    t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy)))
    return math.hypot(ax + t * dx, ay + t * dy)


def local_footprint_radii(nav2_src) -> tuple:
    """local costmap 발자국(다각형 + padding)의 (내접, 외접) 반지름(m). Nav2 계산과 같게
    내접은 원점에서 가장 가까운 변, 외접은 가장 먼 꼭짓점이다. padding은 Nav2 padFootprint처럼
    꼭짓점마다 x · y를 부호 쪽으로 민다(키가 없으면 Nav2 기본 0.01)."""
    local = yaml.safe_load(Path(nav2_src).read_text(encoding="utf-8"))
    for key in LOCAL:
        local = local[key]
    pad = float(local.get("footprint_padding", 0.01))
    points = [[v + (pad if v > 0 else -pad if v < 0 else 0.0) for v in point]
              for point in yaml.safe_load(local["footprint"])]
    edges = zip(points, points[1:] + points[:1])
    return (min(_segment_distance(a, b) for a, b in edges),
            max(math.hypot(x, y) for x, y in points))


def checked_local_inflation(text, inscribed: float, circumscribed: float) -> tuple:
    """"기울기,반지름"을 확인해 (cost_scaling_factor, inflation_radius)로 돌려준다.

    기울기는 0보다 커야 하고 반지름은 몸의 외접 반지름 이상이어야 한다. 또 외접 거리의 팽창 비용이
    1 이상이어야 한다(Nav2 식 int(252 · exp(-기울기 · (거리 - 내접)))): 둘 중 하나라도 어기면
    MPPI CostCritic이 중심 비용 0인 점에서 발자국 검사를 건너뛰어 닿는 자세를 놓칠 수 있다
    (exp/mppi-a3h-2026-12-11 docs/mppi_a3h_criteria_2026-12-11.md 3.3절 (라)).
    """
    floor = circumscribed
    items = str(text).split(",")
    if len(items) != 2 or not all(MASK_NUMBER.match(item.strip()) for item in items):
        raise ValueError(f"local inflation must be two numbers <cost_scaling_factor>,"
                         f"<inflation_radius> like 100,0.0875, got {text!r}")
    factor, radius = (float(item) for item in items)
    if not (math.isfinite(factor) and factor > 0.0):
        raise ValueError(f"local inflation cost_scaling_factor must be above 0, got {items[0]!r}")
    if not (math.isfinite(radius) and radius >= floor):
        raise ValueError(f"local inflation radius must be at least the local footprint's "
                         f"circumscribed radius {floor:.4f} m, got {items[1].strip()!r}")
    edge_cost = int(252 * math.exp(-factor * max(0.0, circumscribed - inscribed)))
    if edge_cost < 1:
        raise ValueError(f"local inflation cost_scaling_factor {items[0].strip()} leaves cost 0 at "
                         f"the circumscribed radius {circumscribed:.4f} m (inscribed "
                         f"{inscribed:.4f} m); use at most "
                         f"{math.floor(10 * math.log(252) / (circumscribed - inscribed)) / 10}")
    return factor, radius


def _number_text(value: float) -> str:
    """반올림 없이 소수로 적는다(지수 표기 없이, 늘 소수점)."""
    out = format(Decimal(repr(value)), "f")
    return out if "." in out else out + ".0"


def _block_end(lines, start: int, indent: int) -> int:
    """start 줄 머리의 블록이 끝나는 줄 번호(뒤 빈 줄은 블록 밖)."""
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or
                                len(lines[end]) - len(lines[end].lstrip()) > indent):
        end += 1
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    return end


def _ctl_block(src_lines, name: str, speed: float, blocks_src) -> list:
    """블록 파일에서 name 블록의 줄을 꺼내 vx_max만 speed로 바꾼다."""
    head = [i for i, line in enumerate(src_lines) if line.rstrip("\r\n") == f"    {name}:"]
    if len(head) != 1:
        raise RuntimeError(f"{blocks_src}: expected one line '    {name}:', found {len(head)}")
    block = [line.rstrip("\r\n") + "\n" for line in src_lines[head[0]:_block_end(src_lines,
                                                                                    head[0], 4)]]
    hits = 0
    for i, line in enumerate(block):
        new, n = re.subn(r"^(      vx_max:\s*)\S+\s*$",
                         rf"\g<1>{_text(speed)}  # make_params.py --speed", line.rstrip("\n"))
        if n:
            block[i], hits = new + "\n", hits + n
    if hits != 1:
        raise RuntimeError(f"{blocks_src}: expected one vx_max line in {name}, found {hits}")
    return block


def with_nav_ctl(text: str, key: str, blocks_src, speed: float) -> str:
    """실물 사본에 key(a3g · a3h1 · tb)의 블록을 더한다. vx_max만 speed로 바꾸고 다른 줄은 그대로 둔다."""
    names = list(NAV_CTLS[key])
    src_text = Path(blocks_src).read_text(encoding="utf-8")
    src = yaml.safe_load(src_text)[CTL[0]][CTL[1]]
    src_lines = src_text.splitlines(keepends=True)
    blocks = []
    for name in names:
        if name not in src:
            raise RuntimeError(f"{blocks_src}: no block {name}")
        # 감속 회전 띠(TurnBandShim)의 속도는 MPPI vx_max를 거치지 않고 바로 나간다. --speed를 낮추면 띠가
        # 그보다 빨리 달리므로 띠 v_max와 같은 속도에서만 받는다(Codex 12-13 16:1x)
        band = src[name].get("turn_band_v_max")
        if band is not None and abs(float(speed) - float(band)) > 1e-9:
            raise ValueError(f"--nav-ctl {key} drives its turn band up to turn_band_v_max {band} m/s "
                             f"whatever --speed says: use --speed {band} (got {speed})")
        blocks += _ctl_block(src_lines, name, speed, blocks_src)
    base = yaml.safe_load(text)
    ctl = base[CTL[0]][CTL[1]]
    plugins = ctl["controller_plugins"]
    if any(name in plugins or name in ctl for name in names):
        raise RuntimeError(f"real controller list already has one of {names}: {plugins}")
    lines = text.splitlines(keepends=True)
    at = [i for i, line in enumerate(lines) if line.startswith("    controller_plugins:")]
    if len(at) != 1 or not lines[at[0]].rstrip().endswith("]"):
        raise RuntimeError("expected one single-line controller_plugins under controller_server")
    note = (f"    # make_params.py --nav-ctl {key}: {CTL_BLOCKS_REL.as_posix()}의 "
            f"{', '.join(names)}(vx_max만 --speed)\n")
    lines[at[0]] = (f"    controller_plugins: {json.dumps(plugins + names)}"
                    f"  # make_params.py --nav-ctl\n")
    out = "".join(lines[:at[0] + 1]) + note + "".join(blocks) + "".join(lines[at[0] + 1:])
    want = copy.deepcopy(base)
    want[CTL[0]][CTL[1]]["controller_plugins"] = plugins + names
    for name in names:
        want[CTL[0]][CTL[1]][name] = dict(copy.deepcopy(src[name]), vx_max=speed)
    if yaml.safe_load(out) != want:
        raise RuntimeError(f"the {key} copy differs from the real copy plus the blocks {names}")
    return out


def with_smac2d(text: str) -> str:
    """planner_server의 GridBased 블록을 Smac 2D 블록으로 바꾼다. 다른 줄은 그대로 둔다."""
    base = yaml.safe_load(text)
    old = base["planner_server"]["ros__parameters"][PLANNER_ID]
    new = {"plugin": SMAC2D_PLUGIN, **copy.deepcopy(SMAC2D),
           **{k: old[k] for k in SMAC2D_KEEP if k in old}}
    lines = text.splitlines(keepends=True)
    top = [i for i, line in enumerate(lines) if line.rstrip("\r\n") == "planner_server:"]
    if len(top) != 1:
        raise RuntimeError("expected one top-level planner_server")
    end_top = _block_end(lines, top[0], 0)
    head = [i for i in range(top[0], end_top) if lines[i].rstrip("\r\n") == f"    {PLANNER_ID}:"]
    if len(head) != 1:
        raise RuntimeError(f"expected one '    {PLANNER_ID}:' under planner_server")
    end = _block_end(lines, head[0], 4)
    body = yaml.safe_dump(new, sort_keys=False, default_flow_style=False).splitlines()
    block = (f"    {PLANNER_ID}:  # make_params.py --planner smac2d"
             f"(exp/smac2d-2026-12-10 값에서 벌점만 4.0, tolerance · allow_unknown은 NavFn 값)\n"
             + "".join(f"      {line}\n" for line in body))
    out = "".join(lines[:head[0]]) + block + "".join(lines[end:])
    want = copy.deepcopy(base)
    want["planner_server"]["ros__parameters"][PLANNER_ID] = new
    if yaml.safe_load(out) != want:
        raise RuntimeError("the smac2d copy differs from the real copy beyond the GridBased block")
    return out


def with_local_inflation(text: str, factor: float, radius: float) -> str:
    """local costmap inflation_layer의 두 키만 바꾼다."""
    out = text
    for target, value in zip(LOCAL_INFLATION_TARGETS, (factor, radius)):
        out = replace_values(out, (target,), _number_text(value),
                             "make_params.py --local-inflation")
    want = copy.deepcopy(yaml.safe_load(text))
    for target, value in zip(LOCAL_INFLATION_TARGETS, (factor, radius)):
        _set(want, target, value)
    if yaml.safe_load(out) != want:
        raise RuntimeError("the local inflation copy differs beyond the two inflation keys")
    return out


# 진행 검사: 운반 로봇이 상자 옆 좁은 틈 앞에서 MPPI가 거의 0인 명령에 8 s 머문 것을 일찍 풀려는 스위치
# (results/2026-12-18/mppi_stuck). 시간을 줄이면서 제자리 회전도 진행으로 친다(PoseProgressChecker):
# 자리만 보는 지금 검사를 3 s로 줄이면 W 앞 끝 방향 회전처럼 정상인 제자리 회전에서도 걸린다(같은 폴더 predict.txt)
PROGRESS = ("controller_server", "ros__parameters", "progress_checker")
PROGRESS_RANGE = (2.0, 10.0)
PROGRESS_FROM = "nav2_controller::SimpleProgressChecker"
PROGRESS_PLUGIN = "nav2_controller::PoseProgressChecker"
PROGRESS_TURN_RAD = 0.5  # Jazzy PoseProgressChecker 기본값


def checked_progress_s(text):
    """비었으면 None(파일 값 10 s), 아니면 PROGRESS_RANGE 안의 초여야 한다."""
    if text is None or text == "":
        return None
    lo, hi = PROGRESS_RANGE
    # fullmatch: match의 $는 끝 줄바꿈 앞에서도 맞아 "3\n"을 받는다(robots.sh가 원격 명령에 그대로 넣는다)
    if not MASK_NUMBER.fullmatch(str(text)) or not lo <= float(text) <= hi:
        raise ValueError(f"progress time must be seconds within {lo} ~ {hi}, got {text!r}")
    return float(text)


def _key_lines(text: str):
    """replace_values와 같은 읽기로 (줄 번호, 들여쓰기, 키 경로)를 차례로 낸다."""
    stack = []
    for i, line in enumerate(text.splitlines(keepends=True)):
        body = line.split("#", 1)[0].rstrip()
        stripped = body.lstrip()
        if not stripped or stripped.startswith("-") or ":" not in stripped:
            continue
        indent = len(body) - len(stripped)
        key = stripped.split(":", 1)[0].strip().strip("\"'")
        while stack and stack[-1][0] >= indent:
            stack.pop()
        stack.append((indent, key))
        yield i, indent, tuple(k for _, k in stack)


def with_progress(text: str, seconds: float) -> str:
    """진행 검사를 seconds로 줄이고, 플러그인을 PoseProgressChecker로 바꿔 제자리 회전(0.5 rad)도 진행으로 친다.
    반경 0.05 m는 그대로 둔다. 원본이 SimpleProgressChecker가 아니거나 각이 이미 있으면 멈춘다."""
    data = yaml.safe_load(text)
    block = data["controller_server"]["ros__parameters"]["progress_checker"]
    if block.get("plugin") != PROGRESS_FROM or "required_movement_angle" in block:
        raise RuntimeError(f"progress_checker is not the plain {PROGRESS_FROM}: {block}")
    note = "make_params.py --progress-s"
    out = replace_values(text, (PROGRESS + ("movement_time_allowance",),), _number_text(seconds), note)
    lines = out.splitlines(keepends=True)
    found = {path: (i, indent) for i, indent, path in _key_lines(out)}
    i, indent = found[PROGRESS + ("plugin",)]
    end = "\n" if lines[i].endswith("\n") else ""
    lines[i] = " " * indent + f'plugin: "{PROGRESS_PLUGIN}"  # {note}{end}'
    i, indent = found[PROGRESS + ("movement_time_allowance",)]
    lines.insert(i + 1, " " * indent + f"required_movement_angle: {_number_text(PROGRESS_TURN_RAD)}  # {note}\n")
    out = "".join(lines)
    want = copy.deepcopy(data)
    want_block = want["controller_server"]["ros__parameters"]["progress_checker"]
    want_block.update(plugin=PROGRESS_PLUGIN, movement_time_allowance=seconds,
                      required_movement_angle=PROGRESS_TURN_RAD)
    if yaml.safe_load(out) != want:
        raise RuntimeError("the progress copy differs beyond the progress checker")
    return out


def with_mppi_regen(text: str) -> str:
    """controller_server의 MPPI 블록마다 regenerate_noises를 true로 한다(매 주기 잡음을 새로 뽑는다).
    MPPI 블록이 하나도 없으면 멈춘다(켠 줄 알았는데 아무것도 안 바뀌는 일이 없게)."""
    data = yaml.safe_load(text)
    ctl = data["controller_server"]["ros__parameters"]
    names = [name for name, block in ctl.items()
             if isinstance(block, dict) and "regenerate_noises" in block]
    if not names:
        raise ValueError("--mppi-regen needs an MPPI controller block (none has regenerate_noises)")
    targets = tuple(("controller_server", "ros__parameters", name, "regenerate_noises") for name in names)
    out = replace_values(text, targets, True, "make_params.py --mppi-regen")
    want = copy.deepcopy(data)
    for target in targets:
        _set(want, target, True)
    if yaml.safe_load(out) != want:
        raise RuntimeError("the mppi regen copy differs beyond regenerate_noises")
    return out


def write_params(speed, out_dir, nav2_src=None, avoid_src=None, fixed_line_check=False,
                 nav_ctl=None, planner=None, local_inflation=None, blocks_src=None,
                 amcl_alpha=None, progress_s=None, mppi_regen=False) -> tuple:
    """두 사본을 out_dir에 쓴다. 확인을 모두 통과해야 쓴다."""
    value = checked_speed(speed)
    nav_ctl = checked_nav_ctl(nav_ctl)
    planner = checked_planner(planner)
    alpha = checked_amcl_alpha(amcl_alpha)
    progress = checked_progress_s(progress_s)
    inflation = None
    if local_inflation is not None and local_inflation != "":
        inflation = checked_local_inflation(
            local_inflation, *local_footprint_radii(find_source(NAV2_REL, nav2_src)))
    nav2 = _converted(find_source(NAV2_REL, nav2_src), NAV2_TARGETS, value, COLLISION_TARGETS,
                      bool(fixed_line_check))
    if nav_ctl and NAV_CTLS[nav_ctl]:
        nav2 = with_nav_ctl(nav2, nav_ctl, find_source(CTL_BLOCKS_REL, blocks_src), value)
    if planner == "smac2d":
        nav2 = with_smac2d(nav2)
    if inflation is not None:
        nav2 = with_local_inflation(nav2, *inflation)
    if alpha is not None:
        nav2 = with_amcl_alpha(nav2, alpha)
    if progress is not None:
        nav2 = with_progress(nav2, progress)
    if mppi_regen:
        nav2 = with_mppi_regen(nav2)
    avoid = _converted(find_source(AVOID_REL, avoid_src), AVOID_TARGETS, value)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / NAV2_NAME).write_text(nav2, encoding="utf-8")
    (out / AVOID_NAME).write_text(avoid, encoding="utf-8")
    return out / NAV2_NAME, out / AVOID_NAME


# ---- launch가 쓰는 도우미 ----
def speed_of(params_file) -> float:
    """만든 nav2_params.yaml의 앞으로 가는 속도(FollowPath, FollowPathThrough는 같아야 한다)."""
    path = Path(params_file)
    if not path.is_file():
        raise FileNotFoundError(f"{path} does not exist: run make_params.py --speed S "
                                f"--out {path.parent} (start.sh does it)")
    ctl = yaml.safe_load(path.read_text(encoding="utf-8"))["controller_server"]["ros__parameters"]
    speeds = {float(ctl[name]["desired_linear_vel"]) for name in FORWARD}
    if len(speeds) != 1:
        raise ValueError(f"{path}: FollowPath and FollowPathThrough speeds differ: {speeds}")
    return speeds.pop()


def horizon_cap(given: str, params_file) -> str:
    """pode_fsm horizon_cap_mps. 비면 컨트롤러 속도, 주면 그 속도 이하여야 한다."""
    speed = speed_of(params_file)
    if not str(given).strip():
        return _text(speed)
    try:
        cap = float(given)
    except ValueError:
        raise ValueError(f"horizon_cap_mps must be a number, got {given!r}") from None
    if not math.isfinite(cap) or not 0.0 < cap <= speed + 1e-9:
        raise ValueError(f"horizon_cap_mps must be above 0 and at most the controller "
                         f"speed {speed} in {params_file}, got {given!r}")
    return _text(cap)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--speed", required=True, help=f"m/s, 0 초과 {MAX_SPEED} 이하")
    parser.add_argument("--out", required=True, type=Path, help="사본을 쓸 폴더")
    parser.add_argument("--nav2-src", help="원본 nav2_params.yaml(기본: 저장소 또는 로봇 src)")
    parser.add_argument("--avoidance-src", help="원본 avoidance.yaml(기본: 같은 곳)")
    parser.add_argument("--fixed-line-check", action="store_true",
                        help="고정 경로 충돌 검사를 켜 둔다(기본: 끔)")
    parser.add_argument("--nav-ctl", metavar="NAME",
                        help="시연 묶음 controller: rpp(지금 그대로) | a3g(A3g 블록) | "
                             "a3h1(A3g · A3h1 블록) | tb(A3g · TB 블록). 기본: 더하지 않음")
    parser.add_argument("--planner", metavar="NAME",
                        help="전역 계획기: navfn(지금 그대로) | smac2d. 기본: 그대로")
    parser.add_argument("--local-inflation", metavar="F,R",
                        help="local costmap inflation_layer의 cost_scaling_factor,inflation_radius"
                             "(반지름은 몸 외접 반지름 이상). 기본: 파일 값")
    parser.add_argument("--amcl-alpha", metavar="V",
                        help="AMCL alpha1 ~ 4({} ~ {}). 기본: 파일 값".format(*AMCL_ALPHA_RANGE))
    parser.add_argument("--progress-s", metavar="S",
                        help="Nav2 진행 검사 시간({} ~ {} s). 제자리 회전도 진행으로 친다"
                             "(PoseProgressChecker). 기본: 파일 값(10 s, 자리만 봄)".format(*PROGRESS_RANGE))
    parser.add_argument("--mppi-regen", action="store_true",
                        help="MPPI 블록마다 regenerate_noises를 켠다(매 주기 잡음을 새로 뽑음). 기본: 끔")
    args = parser.parse_args(argv)
    try:
        nav2, avoid = write_params(args.speed, args.out, args.nav2_src, args.avoidance_src,
                                  args.fixed_line_check, nav_ctl=args.nav_ctl, planner=args.planner,
                                  local_inflation=args.local_inflation, amcl_alpha=args.amcl_alpha,
                                  progress_s=args.progress_s, mppi_regen=args.mppi_regen)
    except (ValueError, FileNotFoundError, RuntimeError) as problem:
        print(f"make_params: {problem}", file=sys.stderr)
        return 2
    print(f"make_params: speed {_text(checked_speed(args.speed))} m/s -> {nav2}, {avoid}")
    print(f"make_params: fixed-line check {'on' if args.fixed_line_check else 'off'}")
    if args.nav_ctl:
        added = ", ".join(NAV_CTLS[args.nav_ctl]) or "none (FollowPathGoal as now)"
        print(f"make_params: nav ctl {args.nav_ctl}, added {added}")
    if args.planner:
        print(f"make_params: planner {args.planner}")
    if args.local_inflation:
        print(f"make_params: local inflation {args.local_inflation}")
    if args.amcl_alpha:
        print(f"make_params: amcl alpha1 ~ 4 = {args.amcl_alpha}")
    if args.progress_s:
        print(f"make_params: progress check {args.progress_s} s, turning in place counts "
              f"({PROGRESS_PLUGIN}, {PROGRESS_TURN_RAD} rad)")
    if args.mppi_regen:
        print("make_params: mppi regenerate_noises on")
    return 0


if __name__ == "__main__":
    sys.exit(main())
