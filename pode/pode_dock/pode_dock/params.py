# ---- 도킹 파라미터 표 (ROS 없음) ----
# 기본값은 도킹 문서 4.3과
# 지금 도킹 코드(podeamr/aruco_parking_integrated.py, dev 55862ea)의 값이다.
# config/dock.yaml과 같은 이름 · 같은 형이어야 한다(test_params가 본다).
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field

SIDE_APPROACHES = ("visual", "stop_measure")
MARKER_IDS = (1, 2, 3)  # 1 측면 도킹, 2 주차, 3 전면 주차


@dataclass(frozen=True)
class DockParams:
    # ---- 도킹 문서 4.3 ----
    dock_markers: list = field(default_factory=list)  # ["WORK:1", "OUTBOUND:3"] 꼴
    marker_length_m: float = 0.05
    target_forward_side_m: float = 0.10       # ID 1 TARGET_FORWARD
    target_forward_park_m: float = 0.15       # ID 2 TARGET_FORWARD
    approach_forward_front_m: float = 0.10    # ID3_APPROACH_FORWARD
    target_forward_front_m: float = 0.18      # ID3_TARGET_FORWARD
    front_side_skip_tol_m: float = 0.005      # ID3_SIDE_SKIP_TOLERANCE
    forward_tol_m: float = 0.005
    lateral_tol_m: float = 0.005
    side_approach: str = "visual"
    settle_s: float = 0.4
    measure_frames: int = 8
    measure_min_frames: int = 5
    measure_timeout_s: float = 2.0
    max_cycles: int = 6
    max_linear: float = 0.03
    min_linear: float = 0.01
    max_angular_side: float = 0.15            # ID1Controller.MAX_ANGULAR
    min_angular: float = 0.05
    odom_move_tol_m: float = 0.002            # ID1Controller.MOVE_TOL
    # ROTATE_TOL · ROTATE_TOLERANCE · FINAL_ROTATE_TOLERANCE
    odom_rotate_tol_deg: float = 1.0
    odom_timeout_s: float = 0.5
    image_timeout_s: float = 0.3              # FRAME_TIMEOUT · MARKER_TIMEOUT
    goal_timeout_s: float = 120.0
    # NO_MOTION(사용자 결정 2026-12-13, 처리기록 30 · 31절):
    # 움직이라는 명령이 이어지는데 odom이 안 움직이면 실패
    no_motion_window_s: float = 1.0
    no_motion_ratio: float = 0.3
    camera_offset_x_m: float = 0.0
    control_hz: float = 20.0
    debug_image: bool = False
    dry_run: bool = False

    # ---- ID 2 · ID 3 (ArucoParking): 지금 코드 값을 소문자 이름으로 ----
    max_angular_park: float = 0.25            # MAX_ANGULAR
    kp_heading: float = 0.7
    kp_rotate: float = 1.2
    kp_linear: float = 1.0
    kp_move_heading: float = 1.0
    ema_alpha: float = 0.3
    final_heading_tolerance_deg: float = 3.0
    align_time_s: float = 0.5
    final_align_time_s: float = 0.5
    forward_align_time_s: float = 0.5
    rotate_settle_time_s: float = 0.3
    move_tolerance_m: float = 0.003           # MOVE_TOLERANCE (ID 2 · 3의 옆 이동 · 후진)
    rotate_timeout_s: float = 30.0
    move_timeout_s: float = 30.0
    final_align_timeout_s: float = 15.0
    forward_timeout_s: float = 30.0
    approach_timeout_s: float = 60.0
    final_rotate_offset_deg: float = 0.0
    reverse_enabled: bool = True
    reverse_distance_m: float = 0.08
    reverse_speed: float = 0.03
    reverse_timeout_s: float = 40.0
    initial_search_speed: float = 0.10
    initial_search_first_time_s: float = 10.0
    initial_search_total_time_s: float = 30.0
    search_speed: float = 0.10
    search_first_time_s: float = 3.0
    search_total_time_s: float = 9.0

    # ---- ID 1 (ID1Controller): 지금 코드 값을 소문자 이름으로 ----
    id1_wall_gap_m: float = 0.06              # WALL_GAP
    id1_phase_timeout_s: float = 40.0         # side_control의 단계별 시간 제한
    id1_stable_time_s: float = 0.5
    id1_search_first_time_s: float = 3.0      # SEARCH_FIRST_TIME
    id1_search_reverse_time_s: float = 6.0    # SEARCH_REVERSE_TIME

    def __post_init__(self):
        if self.side_approach not in SIDE_APPROACHES:
            raise ValueError(f"side_approach must be one of {SIDE_APPROACHES}:"
                             f" {self.side_approach!r}")
        if self.side_approach == "stop_measure":
            # R5b는 개선 단계(S6b)에서 만든다
            raise ValueError("side_approach 'stop_measure' is not implemented yet (S6b)")
        if self.control_hz <= 0:
            raise ValueError("control_hz must be > 0")
        parse_dock_markers(self.dock_markers)


def param_defaults() -> dict:
    """파라미터 이름 → 기본값. 노드가 declare_parameter에 쓴다."""
    out = {}
    for f in dataclasses.fields(DockParams):
        if f.default is not dataclasses.MISSING:
            out[f.name] = f.default
        else:
            out[f.name] = f.default_factory()
    return out


def parse_dock_markers(entries) -> dict[str, int]:
    """["WORK:1", "OUTBOUND:3"] → {"WORK": 1, "OUTBOUND": 3}. 틀린 줄은 ValueError."""
    out: dict[str, int] = {}
    for raw in entries:
        text = str(raw).strip()
        if not text:
            continue
        dock_id, sep, marker = text.partition(":")
        dock_id, marker = dock_id.strip(), marker.strip()
        if not sep or not dock_id or not marker.isdigit() or int(marker) not in MARKER_IDS:
            raise ValueError(f"dock_markers entry must look like 'WORK:1' with id in"
                             f" {MARKER_IDS}: {raw!r}")
        if dock_id in out:
            raise ValueError(f"dock_markers has {dock_id!r} twice")
        out[dock_id] = int(marker)
    return out
