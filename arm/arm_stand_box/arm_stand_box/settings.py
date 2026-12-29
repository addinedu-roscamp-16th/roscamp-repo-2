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
class Config:
    profile: str
    log_dir: str
    robot: RobotLink
    box: BoxSource
    camera: CameraParams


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


def load_config(path=None) -> Config:
    path = Path(path).expanduser() if path else DEFAULT_CONFIG
    data = _table(path, ("profile", "log_dir", "robot", "box", "camera"), path.name)
    config = Config(
        profile=_checked(data["profile"], str, "profile"),
        log_dir=_checked(data["log_dir"], str, "log_dir"),
        robot=_build(RobotLink, data.get("robot", {}), "robot"),
        box=_build(BoxSource, data.get("box", {}), "box"),
        camera=_build(CameraParams, data.get("camera", {}), "camera"))
    if config.box.source not in ("stereo", "replay"):
        raise ValueError("box.source must be stereo or replay")
    return config


def load_replay(path) -> list:
    """[{"pos_m": [3], "quat_wxyz": [4]}, ...]"""
    return json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
