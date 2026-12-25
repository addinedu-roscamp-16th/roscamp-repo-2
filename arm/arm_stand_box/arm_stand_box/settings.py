# ---- 설정 파일 읽기: 장치 설정(config)과 정책 · 보상 묶음(profile). torch를 쓰지 않는다 ----
import json
import math
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
DEFAULT_CONFIG = PACKAGE / "config" / "stand_box.toml"
COMPENSATION_MODES = ("none", "b1", "b2")


# ---- 프로필 ----
@dataclass(frozen=True)
class Compensation:
    mode: str
    servo: str = "servo_comp_v2.json"
    j3: str = "servo_comp_j3.json"


@dataclass(frozen=True)
class RunParams:
    speed: int = 30
    period_s: float = 1.0
    settle_s: float = 0.3
    step_timeout_s: float = 6.0
    start_tol_deg: float = 2.5
    box_tol_mm: float = 5.0
    box_tol_deg: float = 3.0
    box_move_mm: float = 150.0
    max_track_err_deg: float = 8.0
    temp_stop_c: float = 65.0
    j4_stop_c: float = 60.0
    # 아래는 시작 자세 이동과 감시에 쓰는 값. 실물 코드에서 고정값이던 것이라 보통 프로필에 적지 않는다.
    home_tol_deg: float = 5.0             # 시작할 때 팔이 홈에 있어야 한다(새로 더한 조건)
    move_timeout_s: float = 10.0
    home_speed: int = 20                  # HOME으로 돌아갈 때(return_home). 실물 실험에서 쓰던 속도
    move_min_wait_s: float = 0.5
    start_box_move_mm: float = 5.0        # 시작 자세로 가는 동안 상자가 이보다 움직이면 정지
    gripper_closed_max: int = 10
    max_box_age_ms: float = 250.0
    max_rtt_ms: float = 500.0
    detect_timeout_s: float = 10.0


@dataclass(frozen=True)
class VerifyParams:
    min_tilt_deg: float = 80.0
    max_tilt_deg: float = 100.0
    hold_s: float = 3.0


@dataclass(frozen=True)
class Profile:
    name: str
    policy: str
    steps: int
    compensation: Compensation
    step: dict                            # motion.step_plan.StepParams의 칸
    run: RunParams = field(default_factory=RunParams)
    verify: VerifyParams = field(default_factory=VerifyParams)


# ---- 장치 설정 ----
@dataclass(frozen=True)
class RobotLink:
    host: str = ""
    port: int = 5099
    allow_real: bool = False
    timeout_s: float = 2.0


@dataclass(frozen=True)
class BoxSource:
    source: str = "stereo"
    replay_file: str = ""


@dataclass(frozen=True)
class CameraParams:
    left: str = ""
    right: str = ""
    width: int = 1280
    height: int = 720
    fps: int = 30
    fourcc: str = "MJPG"
    driver_buffers: int = 2
    max_pair_skew_ms: float = 30.0
    max_frame_age_ms: float = 250.0


@dataclass(frozen=True)
class PickParams:
    """세운 뒤 집기 · 운반 · 적재 · HOME 복귀(motion/pick_geom.py, pick_load.py).

    기본값은 2026-12-20 새 팔 실물 집기(~/jetcobot_rl_real/box_lay3.py, 집어 들기 성공)의 값이다.
    zero_offset_deg와 poses_file은 현장에서 정해야 하므로 기본값이 없다. 둘 중 하나라도 없으면 집기를 시작하지 않는다.
    """
    zero_offset_deg: tuple = ()           # 모델 각 = 서보 각 + 이 값(6개). F-8에서 정함
    poses_file: str = ""                  # 새 팔에서 녹화한 운반 · 놓기 · 이탈 · HOME 길(서보 각 JSON)
    # 집기 계산(box_lay3/5 그대로)
    depth_mm: float = 19.0                # 상자 윗면에서 손끝까지 잡는 깊이
    hand_offset_mm: tuple = (-6.0, 1.5, 0.0)   # 실물 손 위치 보정(빼고 보냄)
    tilt_candidates_deg: tuple = (-15.0, -18.0, -21.0, -24.0, -27.0)
    pre_mm: float = 48.0                  # 상자 위 자세: 잡는 점에서 손 축으로 뺀 거리
    lift_mm: float = 8.0                  # 잡은 뒤 처음 들기
    min_finger_floor_mm: float = 5.0
    min_body_floor_mm: float = 8.0
    min_joint_margin_deg: float = 3.0
    min_finger_gap_mm: float = 1.5        # 내려갈 때 손가락-상자(손 오차 5가지)
    min_body_gap_mm: float = 3.0
    leg_box_gap_mm: float = 10.0          # 세운 끝 → 상자 위 구간에서 손-상자
    # 상자 자리(HOME 없이 세운 끝에서 잼. box_lay5.py:276-277)
    box_x_mm: tuple = (300.0, 325.0)
    box_y_mm: tuple = (-60.0, -30.0)
    box_max_yaw_deg: float = 12.0
    box_max_tilt_deg: float = 8.0         # 서 있음: 세운 축 기울임
    measure_s: float = 0.7
    measure_min_frames: int = 4
    descend_box_mm: float = 4.0           # 내려가며 상자가 이만큼 움직이면 정지
    descend_box_deg: float = 4.0
    # 그리퍼(값: 0 닫힘 ~ 100 열림)
    open_value: int = 100
    open_min: int = 85                    # 열림 확인
    open_retries: int = 5                 # 안 열리면 다시 보내는 횟수(~/stand_box_real/step.py)
    close_value: int = 20
    grip_min: int = 34                    # 잡은 값 범위(box_lay5.py:331)
    grip_max: int = 60
    held_min: int = 34                    # 들고 있는 동안(box_lay5.py:341)
    held_max: int = 62
    held_value: int = 46                  # 들고 있을 때 손 모양 계산에 쓰는 값
    gripper_wait_s: float = 3.0
    lift_check_mm: float = 2.0            # 8 mm 들었을 때 카메라 z 상승 하한(box_lay 2 ~ 4판. 1.0은 눕히기 전용)
    carry_rise_mm: float = 10.0           # 운반 경로 첫 자세(녹화, 들어 올림)에서 하한. 손에 가려 안 보이면 쥔 값만 봄(F-5에서 정함)
    # 속도(중계 move_to 상한 30 안)
    transit_speed: int = 15
    approach_speed: int = 8
    descend_speed: int = 2
    lift_speed: int = 3
    carry_speed: int = 8                  # 상자를 든 구간(X-3)
    home_speed: int = 15
    arrive_tol_deg: float = 3.5
    fine_tol_deg: float = 1.5             # 상자 위 · 내려가기 · 잡기
    # 적재 판정(X-4): 팔이 빠진 뒤 작업판 위 상자가 사라졌는지
    load_check_s: float = 1.0
    load_min_frames: int = 3              # 이보다 적게 보면(가림 · 카메라 문제) 판정하지 않음 → UNKNOWN
    plate_max_z_mm: float = 70.0          # 이보다 낮게 보이는 상자 = 작업판 위


@dataclass(frozen=True)
class Config:
    profile: str
    log_dir: str
    robot: RobotLink
    box: BoxSource
    camera: CameraParams
    pick: PickParams = field(default_factory=PickParams)


# ---- 읽기: 모르는 이름 · 다른 형 · 0 이하 값은 바로 오류(오타로 안전 값이 빠지지 않게) ----
def _checked(value, kind, where):
    if kind is float and type(value) is int:
        value = float(value)
    if type(value) is not kind:
        raise ValueError(f"{where}: {kind.__name__} expected, got {value!r}")
    if kind is float and not math.isfinite(value):
        raise ValueError(f"{where}: must be finite")
    return value


def _build(cls, table, where):
    if not isinstance(table, dict):
        raise ValueError(f"{where}: a table is expected")
    known = {f.name: f.type for f in fields(cls)}
    unknown = sorted(set(table) - set(known))
    if unknown:
        raise ValueError(f"{where}: unknown keys {unknown}")
    return cls(**{k: _checked(v, known[k], f"{where}.{k}") for k, v in table.items()})


def _positive(obj, where):
    for f in fields(obj):
        value = getattr(obj, f.name)
        if f.type in (int, float) and value <= 0:
            raise ValueError(f"{where}.{f.name}: must be above 0, got {value!r}")
    return obj


def _table(path, known, where):
    with open(path, "rb") as f:
        data = tomllib.load(f)
    unknown = sorted(set(data) - set(known))
    if unknown:
        raise ValueError(f"{where}: unknown keys {unknown}")
    return data


def load_profile(name_or_path: str) -> Profile:
    """이름이면 패키지의 profiles/에서, .toml 경로면 그 파일에서 읽는다."""
    path = (Path(name_or_path).expanduser() if name_or_path.endswith(".toml")
            else PACKAGE / "profiles" / f"{name_or_path}.toml")
    if not path.is_file():
        known = sorted(p.stem for p in (PACKAGE / "profiles").glob("*.toml"))
        raise ValueError(f"no profile {name_or_path!r}, known: {known}")
    data = _table(path, ("policy", "steps", "compensation", "step", "run", "verify"), path.name)
    for key in ("policy", "steps", "compensation", "step"):
        if key not in data:
            raise ValueError(f"{path.name}: {key} is missing")
    compensation = _build(Compensation, data["compensation"], "compensation")
    if compensation.mode not in COMPENSATION_MODES:
        raise ValueError(f"compensation.mode must be one of {COMPENSATION_MODES}")
    steps = _checked(data["steps"], int, "steps")
    if steps < 1:
        raise ValueError("steps: must be 1 or more")
    return Profile(
        name=path.stem, policy=_checked(data["policy"], str, "policy"), steps=steps,
        compensation=compensation, step=dict(data["step"]),
        run=_positive(_build(RunParams, data.get("run", {}), "run"), "run"),
        verify=_positive(_build(VerifyParams, data.get("verify", {}), "verify"), "verify"))


def _pick(table) -> PickParams:
    """[pick] 표. 목록 칸은 숫자 목록으로 받고, 그 밖은 _build와 같은 검사."""
    if not isinstance(table, dict):
        raise ValueError("pick: a table is expected")
    known = {f.name: f for f in fields(PickParams)}
    unknown = sorted(set(table) - set(known))
    if unknown:
        raise ValueError(f"pick: unknown keys {unknown}")
    values = {}
    for key, value in table.items():
        if known[key].type is tuple:
            if not isinstance(value, list) or not all(type(x) in (int, float) and math.isfinite(x)
                                                       for x in value):
                raise ValueError(f"pick.{key}: a list of numbers expected")
            values[key] = tuple(float(x) for x in value)
        else:
            values[key] = _checked(value, known[key].type, f"pick.{key}")
    pick = PickParams(**values)
    for key, n in (("hand_offset_mm", 3), ("box_x_mm", 2), ("box_y_mm", 2)):
        if len(getattr(pick, key)) != n:
            raise ValueError(f"pick.{key}: {n} numbers expected")
    if pick.zero_offset_deg and len(pick.zero_offset_deg) != 6:
        raise ValueError("pick.zero_offset_deg: 6 numbers expected")
    if not pick.tilt_candidates_deg:
        raise ValueError("pick.tilt_candidates_deg: at least one")
    if not (0 <= pick.close_value <= pick.grip_min <= pick.grip_max <= 100
            and pick.held_min <= pick.held_max <= 100 and 0 <= pick.open_min <= pick.open_value <= 100):
        raise ValueError("pick: gripper values must be 0 <= close <= grip_min <= grip_max, open_min <= open <= 100")
    for f in fields(PickParams):
        value = getattr(pick, f.name)
        if f.type in (int, float) and f.name not in ("close_value",) and value <= 0:
            raise ValueError(f"pick.{f.name}: must be above 0, got {value!r}")
    return pick


def load_pick_poses(pick: PickParams) -> dict:
    """새 팔에서 녹화한 서보 각. → {"carry": [[6]...], "place": [6], "exit": [[6]...], "home_path": [[6]...]}.

    파일이 없거나 형식이 틀리면 ValueError. carry · exit는 하나 이상, home_path는 비어도 됨(이탈 끝에서 HOME으로 바로).
    """
    if not pick.poses_file:
        raise ValueError("pick.poses_file is not set")
    path = Path(pick.poses_file).expanduser()
    if not path.is_absolute():
        path = PACKAGE / "config" / path
    data = json.loads(path.read_text(encoding="utf-8"))

    def six(q, where):
        if not isinstance(q, list) or len(q) != 6 or not all(
                type(x) in (int, float) and math.isfinite(x) for x in q):
            raise ValueError(f"{path.name}: {where} must be 6 numbers")
        return [float(x) for x in q]
    poses = {"place": six(data.get("place"), "place")}
    for key, need in (("carry", True), ("exit", True), ("home_path", False)):
        rows = data.get(key)
        if not isinstance(rows, list) or (need and not rows):
            raise ValueError(f"{path.name}: {key} must be a list" + (" with one or more poses" if need else ""))
        poses[key] = [six(q, f"{key}[{i}]") for i, q in enumerate(rows)]
    return poses


def pick_not_ready(pick: PickParams) -> str:
    """집기를 시작할 수 없는 까닭(빈 글이면 준비됨). 팔을 움직이기 전에 본다."""
    if len(pick.zero_offset_deg) != 6:
        return "zero_offset_not_set"
    try:
        load_pick_poses(pick)
    except (OSError, ValueError) as exc:
        return f"poses_not_ready: {exc}"
    return ""


def load_config(path=None) -> Config:
    path = Path(path).expanduser() if path else DEFAULT_CONFIG
    data = _table(path, ("profile", "log_dir", "robot", "box", "camera", "pick"), path.name)
    config = Config(
        profile=_checked(data["profile"], str, "profile"),
        log_dir=_checked(data["log_dir"], str, "log_dir"),
        robot=_build(RobotLink, data.get("robot", {}), "robot"),
        box=_build(BoxSource, data.get("box", {}), "box"),
        camera=_build(CameraParams, data.get("camera", {}), "camera"),
        pick=_pick(data.get("pick", {})))
    if config.box.source not in ("stereo", "replay"):
        raise ValueError("box.source must be stereo or replay")
    return config


def load_replay(path) -> list:
    """[{"pos_m": [3], "quat_wxyz": [4]}, ...]"""
    return json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
