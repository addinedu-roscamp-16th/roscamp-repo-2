"""Gazebo Pode 3대 + 진짜 관제(관제, pode_fsm, Nav2는 진짜, central과 팔은 가짜).
  ros2 launch fleet_gz_sim gz.launch.py layout:=c gui:=false rviz:=none
배치가 월드, 지도, 구역 지도를 고르고, 모든 로봇이 IDLE이면 관제와 가짜들, 시나리오 모니터를 띄운다. 시계는 Gazebo /clock 하나다.
"""
import math
import os
from pathlib import Path

import yaml
from fleet_gz_sim import launch_parts
from fleet_gz_sim.isolation import require_isolated
from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    LogInfo,
    OpaqueFunction,
    RegisterEventHandler,
    Shutdown,
)
from launch.event_handlers import OnProcessExit
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from rclpy import get_rmw_implementation_identifier

ARGS = {
    "layout": ("v7", "배치: v7(기본, 실제 경기장), d2, d, c, 시험용 d2_shelf"),
    "scenario": ("", "시나리오 이름(fleet_gz_sim, fake_robots 순서로 찾음)이나 파일."
                     " 비면 gz_<배치>(주문 8건, 3대)"),
    "gui": ("true", "Gazebo 화면"),
    "rviz": ("fleet", "fleet이면 3대를 한 RViz에(fleet_view), 로봇 이름이면 그 로봇의 Nav2 화면,"
                      " none이면 띄우지 않는다"),
    "heartbeat_timeout_s": ("1.5", "pode_fsm heartbeat 끊김 판정"),
    "fleet": ("true", "false면 로봇이 준비된 뒤에도 관제 · 가짜 central · 팔 · 모니터를 띄우지 않는다"
                      "(로봇에 직접 명령을 보내는 시험용. heartbeat는 시험이 낸다)"),
    # pode_fsm.launch.py와 같은 이름이면 빈 기본값이 그 기본값을 덮으므로 fsm_를 붙인다
    "fsm_follow_watch_s": ("", "pode_fsm follow_watch_s((가) FollowPath 다시 보내기 시간 s)."
                               " 비면 pode_fsm 기본(0, 끔)"),
    "fsm_follow_resend_max": ("", "pode_fsm follow_resend_max(다시 보내기 상한). 비면 pode_fsm 기본"),
    "fsm_loc_trust": ("", "pode_fsm loc_trust(시작 자리 확인 G11). 비면 pode_fsm 기본(true, 켬)"),
    "fsm_loc_trust_recover": ("", "pode_fsm loc_trust_recover(시작 자리 복구). 비면 pode_fsm 기본"),
    "amcl_start_offset": ("", "시험용 '로봇:dx,dy,dyaw도;...'(예 pode3:0.26,0,0). Gazebo 모델은"
                              " 그 자리에 두고 AMCL 시작 자세만 옮긴다(시작 자리 확인 시험)"),
    "sim_amcl": ("real", "AMCL 값: real(기본, 비어도)은 실물 nav2_params.yaml 그대로, legacy는 12-13 15시 전"
                         " 시뮬 값(z_hit 0.95 등, 옛 판을 다시 잴 때만). 그 밖이면 멈춘다"),
    "goal_controller": ("", "운반 로봇(cleaners에 없는 로봇)의 Nav2 goal controller. 비면 기본. 블록 이름이면"
                            " pode_nav_config의 nav_ctl_blocks.yaml 블록(예: FollowPathMPPI_G_settle_A3_e_f_g)을"
                            " 더해 그것으로 몬다. 청소 로봇은 그대로. 블록에 없는 이름이면 멈춘다"),
    "nav_log_level": ("warn", "Nav2 노드 로그 수준"),
    "nav_composition": ("true", "로봇마다 Nav2 노드를 프로세스 하나로. false면 노드마다"
                                "(3대면 DDS 참여자가 LOCALHOST 탐색 한도 32개를 넘는다)"),
    "result_dir": ("gz_result", "시나리오 모니터 결과 폴더"),
    "fleet_params_file": ("", "관제 파라미터 파일. 비우면 설치된 fleet_params.yaml, 경로 없는"
                              " 이름이면 fleet_core/data/<이름>.yaml"),
    "monitor": ("true", "시나리오 판정. 끝나면 launch를 끝낸다"),
    "fake_bridge": ("true", "가짜 central과 함께 브리지 대역(Hello · ReportTrip ·"
                            " /system/mode TEST)을 띄운다. 진짜 브리지를 따로 띄울 때는 false"),
    "estop_stub": ("false", "true면 비상정지 대역(estop 패키지 estop_stub, active=false 한 번)을 관제와 함께"
                            " 띄운다. 진짜 estop 노드와는 같이 쓰지 않는다(발행기는 하나)"),
    "estop_required": ("false", "true면 진짜 pode_fsm · 도킹 대역 · 가짜 작업셀 · 출고 팔이 비상정지 상태를"
                                " 받을 때까지 움직이지 않는다(파라미터 estop_required)"),
    "obstacles": ("", "상자를 놓았다 치우는 일정(fleet_gz_sim/obstacles의 이름이나 파일)."
                      " 비면 장애물 없음. d2_yard_express는 마당 하나, 급행 하나"),
    "sim_dock_stub": ("false", "true면 시뮬 전용 도킹 대역: 도크 지점 근처면 몇 초 뒤 성공."
                               " false면 진짜 pode_fsm(DOCK_UNAVAILABLE)"),
    "fleet_check": ("true", "로봇 사이 최소 거리, 정지 횟수, 쥔 구역 밖 위치 수를"
                            " result_dir/fleet_check.json에"),
    "nav_max_speed": ("", "controller들의 최고 속도(m/s), 0.05~단일 출처."
                          " 비면 pode_nav_config/params/nav_speed.yaml(0.12)"),
    "keepout": ("true", "false면 Nav2 global costmap의 keepout 필터를 띄우지 않는다(비교용)"),
    "nav_pass_through": ("true", "잠금 경계에서 끝나는 이동(final_goal 거짓)을 접근 감속 없는 둘째"
                                " RPP(FollowPathThrough)로. false면 모두 FollowPath(둘 다 뜬다)"),
    "scenario_seed": ("", "시나리오 random 블록을 풀 seed(정수). 비면 파일의 seed"),
    "cleaners": ("", "청소 로봇 이름(띄어 씀, 예: pode3). 비면 모두 운반 로봇"),
    "cleaner_follow_wall": ("false", "true면 청소 로봇(cleaners)의 Nav2에 다섯째 controller"
                                     " FollowWall(pode_follow_wall)을 더하고 pode_fsm의 앞 경로를"
                                     " 모두 그것으로(through 비움). 기본 false: 청소 로봇도 RPP만"
                                     "(main과 같음, 실물 확인 전)"),
    "battery_low_pct": ("", "관제 battery_low_pct(0~100). 주면 그 값을 넣은 파라미터 사본"
                            "(result_dir/fleet_params.yaml)으로 돈다. 비우면 파일 그대로"),
    "fixed_line_collision_check": ("false", "시뮬 전용. true면 고정 경로 controller 셋(FollowPath,"
                                           " Through, Reverse)도 충돌 검사를 켠다. 마당은 늘 켬"),
    "scan_filter": ("true", "좁은 띠 안에서 벽·진열대에 붙은 라이다 점을 costmap에서 지우는 거르개"
                            "(pode_scan_filter). false면 띄우지 않는다(비교용)"),
    "wall_band_m": ("0.05", "스캔 거르개: 벽·진열대에서 이만큼 안의 점을 지운다(m)."
                            " 0.05는 D2 측정으로 고른 값(docs/주행_관제_기술_기록.md 5절)"),
    "peer_obstacles": ("true", "로봇마다 다른 로봇의 몸을 costmap에 찍는다"
                               "(pode_peer_obstacles, 임시): Nav2가 다른 로봇을 피해 길을 짠다."
                               " false면 찍지 않는다(비교용)"),
    "avoidance_package": ("pode_avoidance", "회피 패키지(params/avoidance.yaml과"
                                             " launch/avoidance.launch.py). 회피 담당의 패키지로"
                                             " 바꿀 수 있다"),
    "vision_stand_in": ("false", "true면 로봇마다 임시 비전 대역(회피 패키지)이 상자 표시와 실제"
                                 " 자세로 /<로봇>/vision_obstacles를 내고 비전 관측원을 켠다"),
    "fleet_record": ("false", "true면 관제 기록(fleet_manager --record)을"
                              " result_dir/fleet_record.jsonl에 남긴다. tools/triage,"
                              " tools/avoid_regression.py, tools/replay.py가 읽는다"),
    "use_order_model": ("","true/false: 관제의 use_order_model 파라미터(order 모델이 있는"
                            " 관제만 읽는다). 비우면 params 파일의 값"),
    "plan_keep": ("true", "true(기본)면 Nav2 goal을 다시 계획할 때 길이가 비슷한 다른 길로"
                           " 바꾸지 않고 지금 길을 지킨다(pode_plan_keep). 노드는 sim_stand_in"
                           " 프로세스 안에서 돈다. false면 main과 같다"),
    "cleaner_plan_keep": ("true", "false면 청소 로봇(cleaners)만 길 유지를 끈다(Nav2 기본 트리, pode_fsm은"
                                   " plan, 길 유지 노드 없음). 운반 로봇은 plan_keep을 따른다."
                                   " 기본 true: plan_keep 그대로(12-12 cartq: 다시 보낸 goal에 56 s 전 길)"),
    "nav_bt_xml": ("", "로봇마다 navigate_to_pose 행동 트리(pode_nav_config/bt의 파일 이름이나 절대"
                       " 경로, 비교용). 비면 plan_keep에 따라 기본 트리나 길 유지 트리"),
    "nav_overrides": ("", "로봇마다 Nav2 설정 위에 깊이 덮을 yaml 파일(주행 값 비교용). 비면 없음."
                          " 충돌 검사와 속도 상한은 덮지 못한다"),
    "nav_late": ("", "시험용 '로봇:초'(예 pode2:40). 그 로봇은 위치(AMCL)를 먼저 띄우고 controller·"
                     "planner·bt_navigator만 그만큼 늦게 켠다. 비면 없음"),
    "nav_map_variant": ("", "global costmap 지도 갈래(v7만): 비면 배치 기본(v7은 a1, 1 cm),"
                            " base는 5 cm 지도, b는 칸 중심 규칙, ab는 둘 다, a1은 a 규칙의 1 cm."
                            " 1 cm 지도와 keepout 마스크는 그대로"),
    "peer_standing_shape": ("", "선(IDLE) 로봇을 costmap에 찍는 모양: disc는 달릴 때와 같은 원(반지름"
                                  " 0.075 m), footprint는 몸 발자국(반폭 0.058 m)."
                                  " 비면 cleaners가 있을 때 footprint, 없으면 disc"),
    "peer_lane_m": ("", "선 청소 로봇(cleaners)의 몸에서 보는 로봇 쪽으로 global costmap에만 늘여 찍는 띠 길이(m)."
                        " 계획이 옆줄로 일찍 옮겨 몸 옆을 통로와 나란히 지난다. 0이면 없음."
                        " 비면 cleaners가 있을 때 0.30, 없으면 0"),
    "wheel_shape": ("", "바퀴 충돌 모양: real은 실물 폭(바퀴 바깥면 y ±0.056 m, 바닥은 원판만 닿는다),"
                        " sphere는 제조사 모델(반지름 0.028 m 구라 몸 옆으로 2 cm 넓다), disc는 구동 바퀴"
                        " 간격 자리의 얇은 원판(몸 안쪽). 비면 real"),
    "lidar_noise": ("", "라이다 거리 잡음 표준편차(m). 실물(서 있는 pode2의 scan)에서 잰 값은 0.001~0.002."
                        " 비면 cleaners가 있을 때 0.003, 없으면 모델 기본값 0.02"),
    "scan_filter_aisles": ("", "true면 스캔 거르개의 띠에 진열대 옆 좁은 통로(폭 0.45 m 이하)도 넣는다:"
                               " 통로의 벽·진열대 면에 붙은 라이다 점이 costmap에서 빠진다."
                               " 비면 cleaners가 있을 때 true, 없으면 false"),
}
# 청소 로봇이 있으면 운반 로봇이 붙어 선 청소 로봇 옆을 나란히 지난다: 인자가 비었을 때 (그때 값, 아닐 때 값)
PASS_DEFAULTS = {"peer_standing_shape": ("footprint", "disc"), "peer_lane_m": ("0.30", "0.0"),
                 "wheel_shape": ("real", "real"), "lidar_noise": ("0.003", "0.02"),
                 "scan_filter_aisles": ("true", "false")}
ARMS = "arm_left arm_right arm_ship"


def pass_value(name: str, text: str, cleaners: str) -> str:
    """나란히 지나기에 쓰는 인자 값. 비었으면 청소 로봇이 있는지에 따라 PASS_DEFAULTS에서 고른다."""
    return text.strip() or PASS_DEFAULTS[name][0 if cleaners.strip() else 1]


def flag(text: str, name: str) -> bool:
    """true/false launch 인자. 오타가 조용히 false가 되지 않게 한다."""
    value = text.strip().lower()
    if value not in ("true", "false", "1", "0"):
        raise ValueError(f"{name} must be true or false, got {text!r}")
    return value in ("true", "1")


def bt_xml_of(name: str) -> str:
    """launch 인자 nav_bt_xml: 비면 빈 문자열. 이름이면 pode_nav_config/bt 안의 파일, 절대 경로면 그 파일."""
    name = name.strip()
    if not name:
        return ""
    path = Path(name) if Path(name).is_absolute() else launch_parts.share("pode_nav_config") / "bt" / name
    if not path.is_file():
        raise ValueError(f"nav_bt_xml: no such behavior tree file: {path}")
    return str(path)


def late_of(text: str, robots) -> dict[str, float]:
    """nav_late '로봇:초'를 {로봇: 초}로. 틀린 값이면 launch를 멈춘다."""
    if not text:
        return {}
    robot, _, seconds = text.partition(":")
    try:
        delay = float(seconds)
    except ValueError:
        delay = -1.0
    if robot not in robots or delay <= 0:
        raise ValueError(f"nav_late must be ROBOT:SECONDS with a robot of {list(robots)}: {text!r}")
    return {robot: delay}


def amcl_offsets_of(text: str, robots) -> dict[str, tuple[float, float, float]]:
    """amcl_start_offset '로봇:dx,dy,dyaw도;...'를 {로봇: (dx, dy, dyaw rad)}로. 틀리면 멈춘다."""
    out = {}
    for part in filter(None, (p.strip() for p in text.split(";"))):
        robot, sep, nums = part.partition(":")
        try:
            dx, dy, deg = (float(v) for v in nums.split(","))
        except ValueError:
            sep = ""
        if not sep or robot not in robots:
            raise ValueError(f"amcl_start_offset must be ROBOT:DX,DY,DYAW_DEG[;...] with a robot"
                             f" of {list(robots)}: {text!r}")
        out[robot] = (dx, dy, math.radians(deg))
    return out


def overrides_of(path: str) -> dict | None:
    """launch 인자 nav_overrides: 비면 None. 파일은 매핑이어야 하고 controller의 plugin은 바꾸지 못한다."""
    if not path.strip():
        return None
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data:
        raise ValueError(f"nav_overrides must be a non-empty yaml mapping: {path}")
    server = data.get("controller_server", {})
    if not isinstance(server, dict) or not isinstance(server.get("ros__parameters", {}), dict):
        raise ValueError("nav_overrides: controller_server.ros__parameters must be a mapping")
    swapped = sorted(_plugin_keys(server))
    if swapped:
        raise ValueError(f"nav_overrides may not swap a controller plugin: {', '.join(swapped)}")
    return data


def _plugin_keys(tree: dict | list, prefix: str = "") -> list[str]:
    found = []
    mapping = isinstance(tree, dict)
    for key, value in tree.items() if mapping else enumerate(tree):
        name = f"{prefix}{key}"
        if mapping and (key == "plugin" or str(key).endswith(".plugin")):
            found.append(name)
        if isinstance(value, dict | list):
            found += _plugin_keys(value, f"{name}.")
    return found


def params_file_of(value: str) -> str:
    """""는 "", 경로는 그대로, 이름만 있으면 fleet_core/data/<이름>.yaml."""
    from fleet_core.common.params import DEFAULT_PARAMS
    if not value or "/" in value or value.endswith(".yaml"):
        return value
    path = DEFAULT_PARAMS.parent / f"{value}.yaml"
    if not path.is_file():
        raise ValueError(f"fleet_params_file {value!r}: no {path}")
    return str(path)


def seed_of(text: str) -> int | None:
    """scenario_seed: ""는 파일의 seed. 오타가 조용히 파일의 seed가 되지 않게 한다."""
    if not text.strip():
        return None
    try:
        seed = int(text)
    except ValueError:
        raise ValueError(f"scenario_seed must be an integer, got {text!r}") from None
    if seed < 0:  # 노드에서는 음수가 '파일의 seed'라는 뜻이다
        raise ValueError(f"scenario_seed must be 0 or more, got {text!r}")
    return seed


def battery_low_of(text: str) -> float | None:
    """battery_low_pct: ""면 파라미터 파일을 건드리지 않는다."""
    if not text.strip():
        return None
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"battery_low_pct must be a number from 0 to 100, got {text!r}") from None
    if not (math.isfinite(value) and 0.0 <= value <= 100.0):
        raise ValueError(f"battery_low_pct must be a number from 0 to 100, got {text!r}")
    return value


def params_for(params_file: str, result_dir: str, battery_low_pct: str = "") -> str:
    """관제 노드가 읽는 파라미터 파일. traffic_mode zones가 아니면 launch를 멈추고, battery_low_pct가 있으면 그 값의 사본을 쓴다."""
    import yaml
    from fleet_core.common.params import DEFAULT_PARAMS, load_params
    from fleet_core.traffic.modes import ZONES
    source = Path(params_file) if params_file else DEFAULT_PARAMS
    mode = load_params(source).traffic_mode
    if mode != ZONES:
        raise ValueError(f"{source} has traffic_mode {mode!r}; the Gazebo fleet runs {ZONES!r}")
    battery = battery_low_of(battery_low_pct)
    if battery is None:
        return params_file
    values = yaml.safe_load(source.read_text(encoding="utf-8"))
    copy = Path(result_dir) / "fleet_params.yaml"
    if copy.resolve() == source.resolve() or (copy.exists() and copy.samefile(source)):
        raise ValueError(f"fleet_params_file {source} is where the params copy goes;"
                         " give another result_dir")
    values["battery_low_pct"] = battery  # 키 검사는 fleet_core가 한다
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_text(yaml.safe_dump(values, sort_keys=False, allow_unicode=True),
                    encoding="utf-8")
    return str(copy)


def fleet(scenario_file: str, robots: list[str], result_dir: str, monitor: bool,
          layout: str, params_file: str = "", obstacles_file: str = "", check: bool = True,
          scenario_seed: int | None = None, use_order_model: bool | None = None,
          record: str = "", cleaners: str = "", bridge: bool = True,
          estop_stub: bool = False, estop_required: bool = False) -> list:
    """진짜 관제와 가짜 작업셀, 출고 팔, central, 모니터, 장애물(있으면). 모두 Gazebo 시계.
    record: 관제 기록 파일(비면 안 남김). layout: map_file(배치 이름). scenario_seed, use_order_model: None이면 넘기지 않는다.
    cleaners: 관제 노드 파라미터 cleaners(청소 로봇 이름). 비면 넘기지 않는다.
    bridge: 가짜 central과 함께 브리지 대역(fake_bridge_node)을 띄울지.
    estop_stub: 비상정지 대역(estop_stub)을 띄울지. estop_required: 가짜 작업셀 · 팔 노드 파라미터(ES-10).
    """
    from fake_robots.common import split_fake_arms
    from fleet_core.fleet_map import load_fleet_map
    map_file = {"map_file": layout}
    seed = {} if scenario_seed is None else {"scenario_seed": scenario_seed}
    common = {"use_sim_time": True, "scenario_file": scenario_file, **map_file, **seed}

    def fake(executable, name, **extra):
        return Node(package="fake_robots", executable=executable, name=name, output="screen",
                    parameters=[{**common, **extra}])

    estop = {"estop_required": estop_required}  # 로봇 노드(작업셀 · 팔)에만. common에는 넣지 않는다
    actions = [Node(package="fleet_manager", executable="fleet_manager_node", name="fleet_manager",
                    output="screen", arguments=["--record", record] if record else [],
                    parameters=[{"use_sim_time": True, "robots": robots,
                                 "params_file": params_file, **map_file,
                                 **({} if use_order_model is None
                                    else {"use_order_model": use_order_model}),
                                 **({"cleaners": cleaners} if cleaners else {})}])]
    workcell, _, swap_arms = split_fake_arms(ARMS, load_fleet_map(layout))
    if workcell:
        actions.append(fake("fake_workcell_node", "fake_workcell", **estop))
    actions += [fake("fake_arm_node", f"fake_{arm}", arm_id=arm, **estop) for arm in swap_arms]
    if estop_stub:
        stub = Node(package="estop", executable="estop_stub", name="estop_stub",
                    output="screen")
        actions.append(stub)
        # 대역은 진짜 estop 노드를 보면 종료 코드 1로 물러난다. 그때 실행 전체를 멈춘다
        actions.append(RegisterEventHandler(OnProcessExit(
            target_action=stub,
            on_exit=[LogInfo(msg="비상정지 대역이 끝났습니다(진짜 비상정지 노드와 함께 띄웠을 수 있음). 실행을 멈춥니다."),
                     Shutdown(reason="estop_stub exited")])))
    actions.append(fake("fake_central_node", "fake_central", params_file=params_file))
    # 끝 보고는 브리지(Hello · ReportTrip)를 거쳐야 central에 간다(fleet_manager report_queue.py)
    if bridge:
        actions.append(fake("fake_bridge_node", "fake_bridge"))
    if obstacles_file:
        # 로봇 실제 위치를 보고 비어 있을 때만 놓는다. 일정 시각은 Gazebo 시계
        actions.append(Node(package="fleet_gz_sim", executable="sim_obstacles",
                            name="sim_obstacles", output="screen",
                            parameters=[{"use_sim_time": True, "robots": robots,
                                         "obstacles_file": obstacles_file, **map_file}]))
    probe = {"use_sim_time": True, "robots": robots, "result_dir": result_dir, "settle_s": 2.0}
    if check:
        # recovery_probe는 같은 프로세스에서 돈다(DDS 참여자 절약)
        actions.append(Node(package="fleet_gz_sim", executable="fleet_check", name="fleet_check",
                            output="screen",
                            parameters=[{**probe, "recovery_probe": True,
                                         "output": str(Path(result_dir) / "fleet_check.json"),
                                         **map_file}]))
    else:
        actions.append(Node(package="fleet_gz_sim", executable="recovery_probe",
                            name="recovery_probe", output="screen", parameters=[probe]))
    if monitor:
        node = Node(package="fake_robots", executable="scenario_monitor_node",
                    name="scenario_monitor", output="screen",
                    parameters=[{**common, "result_dir": result_dir, "params_file": params_file}],
                    on_exit=Shutdown())
        actions.append(node)
    return actions


def fleet_rviz(robots: list[str], layout: str) -> list:
    """3대를 한 RViz에. 위치는 fleet_view 마커로 그린다."""
    config = launch_parts.share("fleet_gz_sim") / "rviz" / "fleet_view.rviz"
    return [Node(package="fleet_gz_sim", executable="fleet_view", name="fleet_view",
                 output="screen",
                 parameters=[{"use_sim_time": True, "robots": robots, "map_file": layout}]),
            Node(package="rviz2", executable="rviz2", name="fleet_rviz", output="log",
                 arguments=["-d", str(config)], parameters=[{"use_sim_time": True}])]


def _start(context):
    # 노드는 launch의 작업 폴더를 물려받는다(cwd를 따로 주면 그 폴더도 검사).
    require_isolated(os.environ, rmw=get_rmw_implementation_identifier(), workdir=Path.cwd())
    from fleet_core.fleet_map import load_fleet_map
    from fleet_gz_sim.fleet_setup import (
        arena_for,
        check_fits,
        has_low_battery,
        layout_of,
        narrow_strips,
        obstacles_path,
        read_scenario,
        scenario_path,
        start_nodes,
        start_poses,
    )
    from fleet_gz_sim.obstacles import load_schedule

    def value(name):
        return LaunchConfiguration(name).perform(context)

    def passing(name):
        return pass_value(name, value(name), value("cleaners"))

    layout = layout_of(value("layout"))
    gz_share, fake_share = launch_parts.share("fleet_gz_sim"), launch_parts.share("fake_robots")
    scenario_file = str(scenario_path(value("scenario") or f"gz_{layout}", gz_share, fake_share))
    arena = arena_for(layout, gz_share, value("nav_map_variant").strip())
    site = load_fleet_map(layout)
    scenario_seed = seed_of(value("scenario_seed"))
    data = read_scenario(scenario_file)
    check_fits(data, Path(scenario_file).name, layout, scenario_seed)
    obstacles_file = obstacles_path(value("obstacles"), gz_share)
    if obstacles_file:
        load_schedule(obstacles_file, site)  # 틀린 일정이면 Gazebo를 띄우기 전에 멈춘다
    poses = start_poses(site, start_nodes(site, data))
    robots = list(poses)
    composed = flag(value("nav_composition"), "nav_composition")
    stub = flag(value("sim_dock_stub"), "sim_dock_stub")
    check = flag(value("fleet_check"), "fleet_check")
    through = flag(value("nav_pass_through"), "nav_pass_through")
    keepout = flag(value("keepout"), "keepout")
    fixed_check = flag(value("fixed_line_collision_check"), "fixed_line_collision_check")
    strips = (narrow_strips(site, float(value("wall_band_m")),
                            aisles=flag(passing("scan_filter_aisles"), "scan_filter_aisles"))
              if flag(value("scan_filter"), "scan_filter") else "")
    peers = flag(value("peer_obstacles"), "peer_obstacles")
    walls = (set(value("cleaners").split())
             if flag(value("cleaner_follow_wall"), "cleaner_follow_wall") else set())
    stand_in = flag(value("vision_stand_in"), "vision_stand_in")
    keep = flag(value("plan_keep"), "plan_keep")
    # 길 유지를 끄는 로봇: cleaner_plan_keep:=false면 청소 로봇
    unkept = (set() if flag(value("cleaner_plan_keep"), "cleaner_plan_keep")
              else set(value("cleaners").split()))
    bt_xml = bt_xml_of(value("nav_bt_xml"))
    if unkept and bt_xml:  # 같은 트리를 모든 로봇에 주므로 길 유지 트리면 청소 로봇이 계획 서버를 못 찾는다
        raise ValueError("cleaner_plan_keep:=false with nav_bt_xml: the given tree goes to the cleaner too; give one of them")
    params_file = params_for(params_file_of(value("fleet_params_file")), value("result_dir"),
                             value("battery_low_pct"))
    max_speed = launch_parts.speed_of(value("nav_max_speed"))
    nav_overrides = overrides_of(value("nav_overrides"))
    late = late_of(value("nav_late"), poses)
    # low_battery가 있을 때만 pode_fsm이 sim_stand_in의 배터리를 본다
    battery = has_low_battery(data, scenario_seed)
    fsm_names = ("follow_watch_s", "follow_resend_max", "loc_trust", "loc_trust_recover")
    fsm_extra = {name: value(f"fsm_{name}").strip() for name in fsm_names
                 if value(f"fsm_{name}").strip()}
    estop_stub = flag(value("estop_stub"), "estop_stub")
    estop_required = flag(value("estop_required"), "estop_required")
    # 진짜 pode_fsm에는 launch 인자로 넘긴다(pode_fsm.launch.py가 선언하면 파라미터가 된다)
    fsm_extra["estop_required"] = str(estop_required).lower()
    amcl_offsets = amcl_offsets_of(value("amcl_start_offset"), robots)
    sim_amcl = launch_parts.sim_amcl_of(value("sim_amcl"))  # 오타면 Gazebo를 띄우기 전에 멈춘다
    goal_controller = launch_parts.goal_controller_of(value("goal_controller"))  # 오타면 Gazebo를 띄우기 전에 멈춘다
    cleaner_names = set(value("cleaners").split())
    actions = [*launch_parts.world(flag(value("gui"), "gui"), arena.world),
               launch_parts.bridge(robots)]
    for robot, (x, y, yaw) in poses.items():
        actions += launch_parts.pode(robot, x, y, yaw,
                                      nav_map=arena.nav_map, nav_map_fine=arena.nav_map_fine,
                                      keepout_mask=arena.keepout_mask if keepout else "",
                                      heartbeat_timeout_s=value("heartbeat_timeout_s"),
                                      nav_log_level=value("nav_log_level"),
                                      rviz=robot == value("rviz"), dock_aside=stub,
                                      nav_composition=composed,
                                      through_controller_id=(launch_parts.THROUGH_CONTROLLER
                                                             if through else ""),
                                      nav_max_speed=max_speed, fixed_line_check=fixed_check,
                                      narrow_strips=strips,
                                      wall_band_m=float(value("wall_band_m")),
                                      peer_layer=peers, nav_overrides=nav_overrides,
                                      avoidance_package=value("avoidance_package"),
                                      vision_stand_in=stand_in,
                                      plan_keep=keep and robot not in unkept, plan_keep_node=False,
                                      bt_xml=bt_xml,
                                      navigation_delay_s=late.get(robot, 0.0),
                                      wheel_shape=passing("wheel_shape"),
                                      lidar_noise=float(passing("lidar_noise")),
                                      battery_topic=(launch_parts.BATTERY_TOPIC.format(robot=robot)
                                                     if battery else ""),
                                      follow_wall=robot in walls, fsm_extra=fsm_extra,
                                      amcl_offset=amcl_offsets.get(robot), sim_amcl=sim_amcl,
                                      goal_controller="" if robot in cleaner_names else goal_controller)
    if value("rviz") == "fleet":
        actions += fleet_rviz(robots, layout)
    actions.append(Node(package="fleet_gz_sim", executable="sim_stand_in", name="sim_stand_in",
                        output="screen",
                        parameters=[{"use_sim_time": True, "robots": robots,
                                     "scenario_file": scenario_file, "dock_stub": stub,
                                     "estop_required": estop_required,
                                     "peer_obstacles": peers,
                                     "peer_standing_shape": passing("peer_standing_shape"),
                                     "peer_lane_robots": ",".join(value("cleaners").split()),
                                     "peer_lane_m": float(passing("peer_lane_m")),
                                     "plan_keep_nodes": keep,
                                     "plan_keep_skip": ",".join(r for r in robots if r in unkept),
                                     "map_file": layout,
                                     **({} if scenario_seed is None
                                        else {"scenario_seed": scenario_seed})}]))
    wait = Node(package="fleet_gz_sim", executable="wait_ready", name="wait_ready",
                output="screen", parameters=[{"robots": robots}])
    monitor = flag(value("monitor"), "monitor")
    bridge = flag(value("fake_bridge"), "fake_bridge")
    record = (str(Path(value("result_dir")) / "fleet_record.jsonl")
              if flag(value("fleet_record"), "fleet_record") else "")
    order = (None if not value("use_order_model").strip()
             else flag(value("use_order_model"), "use_order_model"))

    def after_wait(event, _context):
        if event.returncode != 0:
            return [LogInfo(msg="fleet_gz_sim: 로봇이 IDLE이 되지 않아 끝낸다"), Shutdown()]
        if not flag(value("fleet"), "fleet"):
            return []
        return fleet(scenario_file, robots, value("result_dir"), monitor, layout,
                     params_file, obstacles_file, check, scenario_seed, order, record,
                     LaunchConfiguration("cleaners", default="").perform(context), bridge,
                     estop_stub, estop_required)

    actions += [wait, RegisterEventHandler(OnProcessExit(target_action=wait, on_exit=after_wait))]
    return actions


def generate_launch_description():
    return LaunchDescription([
        *(DeclareLaunchArgument(name, default_value=default, description=text)
          for name, (default, text) in ARGS.items()),
        OpaqueFunction(function=_start),
    ])
