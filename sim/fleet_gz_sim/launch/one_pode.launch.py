"""Gazebo에서 Pode 한 대를 Nav2, pode_fsm과 함께 돌린다. 관제(fleet_manager)는 띄우지 않는다.
  ros2 launch fleet_gz_sim one_pode.launch.py layout:=c start:=P-2 gui:=false rviz:=false
주행은 drive_check나 RViz 2D Goal Pose로 시킨다. 격리 검사(isolation.py)를 통과해야 뜬다. still_pode:="x,y,yaw"는 서 있기만 하는 Pode를 놓는다.
"""
import os
from pathlib import Path

from fleet_gz_sim import launch_parts
from fleet_gz_sim.isolation import require_isolated
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from rclpy import get_rmw_implementation_identifier

ARGS = {
    "namespace": ("pode1", "로봇 이름이자 namespace"),
    "layout": ("v7", "배치: v7(기본, 실제 경기장), d2, d, c, 시험용 d2_shelf"),
    "start": ("", "시작 지점(구역 지도의 지점 이름). 방향은 그 지점의 yaw. 비면 인자 없는"
                  " drive_check가 그 배치에서 고르는 계획의 시작(v7은 O_IN, 그 밖은 P-1)"),
    "gui": ("true", "Gazebo 화면"),
    "rviz": ("true", "RViz"),
    "avoidance_switch": ("false", "격리된 한 대 Gazebo에서 회피 속도 선택기와 FSM 전환 시험"),
    "avoidance_demo_path": ("false", "한 대 회피 시연: Nav2 전역 경로가 상자를 우회하지 않게 한다."
                            " avoidance_switch:=true keepout:=false와 함께 사용"),
    "fsm": ("true", "pode_fsm(move_to, retreat, dock, state)"),
    "heartbeat_timeout_s": ("1.5", "pode_fsm heartbeat 끊김 판정. 0이면 서지 않는다"),
    "nav_log_level": ("warn", "Nav2 노드 로그 수준"),
    "sim_amcl": ("real", "AMCL 값: real(기본, 비어도)은 실물 nav2_params.yaml 그대로, legacy는 12-13 15시 전"
                         " 시뮬 값(z_hit 0.95 등, 옛 판을 다시 잴 때만). 그 밖이면 멈춘다"),
    "nav_max_speed": ("", "controller들의 최고 속도(m/s), 0.05~단일 출처."
                          " 비면 pode_nav_config/params/nav_speed.yaml(0.12)"),
    "keepout": ("true", "false면 global costmap keepout 필터를 띄우지 않는다(비교용)"),
    "keepout_mask_file": ("", "시뮬 시험. 경기장의 keepout 마스크 대신 쓸 마스크 yaml(map_server 형식)."
                              " 비면 경기장의 마스크"),
    "still_pode": ("", "x,y,yaw: 서 있기만 하는 둘째 Pode(pode_still)를 놓는다. 비면 없음"),
    "nav_overrides": ("", "Nav2 설정 위에 덮을 yaml 파일(시뮬 전용, 비교용). 비면 없음"),
    "obstacles": ("", "상자를 놓았다 치우는 일정(fleet_gz_sim/obstacles의 이름이나 파일)"),
    "lidar_noise": ("", "라이다 거리 잡음 표준편차(m, 비교용). 비면 모델 기본값 0.02"),
    "wheel_shape": ("real", "바퀴 충돌 모양: real(기본)은 실물 폭(바퀴 바깥면 y ±0.056 m, 바닥은 원판만"
                           " 닿는다), sphere는 제조사 모델(반지름 0.028 m 구라 몸 옆으로 2 cm 넓다),"
                           " disc는 구동 바퀴 간격 자리의 얇은 원판(pode_model.py)"),
    "scan_filter": ("true", "좁은 띠 안에서 벽·진열대에 붙은 라이다 점을 costmap에서 지우는 거르개"
                            "(pode_scan_filter). false면 띄우지 않는다(비교용)"),
    "wall_band_m": ("0.05", "스캔 거르개: 벽·진열대에서 이만큼 안의 점을 지운다(m)."
                            " 0.05는 D2 측정으로 고른 값(fixed_line_results.md)"),
    "plan_keep": ("true", "true(기본)면 Nav2 goal을 다시 계획할 때 길이가 비슷한 다른 길로"
                           " 바꾸지 않고 지금 길을 지킨다(pode_plan_keep). false면 main과 같다"),
    "bt_after_plan_keep": ("true", "plan_keep:=true일 때 true(기본)면 주행 쪽 Nav2를"
                                   " compute_path_keep 서버가 보인 뒤에 켠다. false면 예전 순서"
                                   "(켜는 순서 경합 재현용)"),
    "plan_keep_delay_s": ("0", "시험용(켜는 순서 경합 재현): 0보다 크면 길 유지 노드를 이만큼(초)"
                               " 늦게 띄운다"),
    "aisle_first": ("false", "시뮬 시험. true면 전역 costmap 장애물 층을 끈 채 통로 안에서 지나가 보고,"
                             " 못 움직이면 aisle_first 노드가 켜서 돌아가게 한다. false면 main과 같다"),
    "fixed_line_collision_check": ("false", "시뮬 전용. true면 고정 경로 controller 셋도 충돌"
                                           " 검사를 켠다. 마당 goal(FollowPathGoal)은 늘 켬"),
    "mppi_auto": ("true", "false면 비교용 FollowPathMPPI(dt 0.05)를 controller 목록에 저절로"
                          " 더하지 않는다(10 Hz MPPI 단계 묶음)"),
    "nav_map_variant": ("", "global costmap 지도 갈래(v7만): 비면 배치 기본(v7은 a1, 1 cm),"
                            " base는 5 cm 지도, b는 칸 중심 규칙, ab는 둘 다, a1은 a 규칙의 1 cm."
                            " 1 cm 지도와 keepout 마스크는 그대로"),
}
STILL = "pode_still"


def still_pose(text: str) -> tuple[float, float, float] | None:
    if not text.strip():
        return None
    try:
        x, y, yaw = (float(v) for v in text.split(","))
    except ValueError:
        raise ValueError(f"still_pode must be x,y,yaw, got {text!r}") from None
    return x, y, yaw


def _start(context):
    # 노드는 launch의 작업 폴더를 물려받는다(gz.launch.py와 같은 검사)
    require_isolated(os.environ, rmw=get_rmw_implementation_identifier(), workdir=Path.cwd())
    import yaml
    from fleet_core.fleet_map import load_fleet_map
    from fleet_gz_sim.fleet_setup import (
        arena_for,
        layout_of,
        narrow_strips,
        obstacles_path,
        start_poses,
    )
    from fleet_gz_sim.obstacles import load_schedule
    from fleet_gz_sim.stage2_plan import pick_layout_plan, start_node
    from launch_ros.actions import Node

    def value(name):
        return LaunchConfiguration(name).perform(context)

    on = {name: value(name).lower() in ("true", "1")
          for name in ("gui", "rviz", "fsm", "keepout", "scan_filter")}
    fixed_check = value("fixed_line_collision_check").strip().lower()
    if fixed_check not in ("true", "false", "1", "0"):  # 오타가 '끔'으로 바뀌지 않게
        raise ValueError(f"fixed_line_collision_check must be true or false, got {fixed_check!r}")
    auto_mppi = value("mppi_auto").strip().lower()
    if auto_mppi not in ("true", "false", "1", "0"):
        raise ValueError(f"mppi_auto must be true or false, got {auto_mppi!r}")
    keep = value("plan_keep").strip().lower()
    if keep not in ("true", "false", "1", "0"):
        raise ValueError(f"plan_keep must be true or false, got {keep!r}")
    bt_after = value("bt_after_plan_keep").strip().lower()
    if bt_after not in ("true", "false", "1", "0"):
        raise ValueError(f"bt_after_plan_keep must be true or false, got {bt_after!r}")
    aisle = value("aisle_first").strip().lower()
    if aisle not in ("true", "false", "1", "0"):
        raise ValueError(f"aisle_first must be true or false, got {aisle!r}")
    sim_amcl = launch_parts.sim_amcl_of(value("sim_amcl"))
    mask_file = value("keepout_mask_file").strip()
    if mask_file and not Path(mask_file).is_file():  # 없는 파일이면 Gazebo를 띄우기 전에 멈춘다
        raise ValueError(f"keepout_mask_file {mask_file!r} is not a file")
    switch = value("avoidance_switch").strip().lower()
    if switch not in ("true", "false"):
        raise ValueError("avoidance_switch must be true or false")
    demo_path = value("avoidance_demo_path").strip().lower()
    if demo_path not in ("true", "false"):
        raise ValueError("avoidance_demo_path must be true or false")
    if switch == "true" and not on["fsm"]:
        raise ValueError("avoidance_switch needs fsm:=true")
    if demo_path == "true" and (switch != "true" or on["keepout"] or not value("obstacles")):
        raise ValueError("avoidance_demo_path needs avoidance_switch:=true, keepout:=false,"
                         " and an obstacles schedule")
    layout = layout_of(value("layout"))
    site = load_fleet_map(layout)
    arena = arena_for(layout, launch_parts.share("fleet_gz_sim"),
                      value("nav_map_variant").strip())
    ns = value("namespace")
    # 비면 drive_check 계획의 시작 지점
    start = value("start").strip() or start_node(pick_layout_plan(layout, None)[1])
    if start not in site.nodes:
        raise ValueError(f"start {start!r} is not a node of {site.name}")
    x, y, yaw = start_poses(site, {ns: start})[ns]
    overrides = None
    if value("nav_overrides"):
        overrides = yaml.safe_load(Path(value("nav_overrides")).read_text(encoding="utf-8"))
    if aisle in ("true", "1"):
        overrides = launch_parts.with_aisle_first(overrides)
    if demo_path == "true":
        if aisle in ("true", "1"):
            raise ValueError("avoidance_demo_path and aisle_first cannot run together")
        overrides = launch_parts.with_avoidance_demo_path(overrides)
    obstacles_file = obstacles_path(value("obstacles"), launch_parts.share("fleet_gz_sim"))
    if obstacles_file:
        load_schedule(obstacles_file, site)  # 틀린 일정이면 Gazebo를 띄우기 전에 멈춘다
    actions = [*launch_parts.world(on["gui"], arena.world),
               launch_parts.bridge([ns]),
               *launch_parts.pode(ns, x, y, yaw, nav_map=arena.nav_map,
                                   nav_map_fine=arena.nav_map_fine,
                                   keepout_mask=((mask_file or arena.keepout_mask)
                                                 if on["keepout"] else ""),
                                   heartbeat_timeout_s=value("heartbeat_timeout_s"),
                                   nav_log_level=value("nav_log_level"),
                                   nav_max_speed=launch_parts.speed_of(value("nav_max_speed")),
                                   fsm=on["fsm"], rviz=on["rviz"], nav_overrides=overrides,
                                   fixed_line_check=fixed_check in ("true", "1"),
                                   narrow_strips=narrow_strips(site, float(value("wall_band_m")))
                                   if on["scan_filter"] else "",
                                   wall_band_m=float(value("wall_band_m")),
                                   plan_keep=keep in ("true", "1"),
                                   bt_after_plan_keep=bt_after in ("true", "1"),
                                   plan_keep_delay_s=float(value("plan_keep_delay_s")),
                                   auto_mppi=auto_mppi in ("true", "1"), sim_amcl=sim_amcl,
                                   lidar_noise=(float(value("lidar_noise"))
                                                if value("lidar_noise") else None),
                                   wheel_shape=value("wheel_shape"),
                                   avoidance_switch=switch == "true")]
    if aisle in ("true", "1"):
        actions.append(launch_parts.aisle_first(ns))
    if obstacles_file:
        actions.append(Node(package="fleet_gz_sim", executable="sim_obstacles",
                            name="sim_obstacles", output="screen",
                            parameters=[{"use_sim_time": True, "robots": [ns],
                                         "obstacles_file": obstacles_file, "map_file": layout}]))
    still = still_pose(value("still_pode"))
    if still is not None:
        actions += launch_parts.model(STILL, *still, wheel_shape=value("wheel_shape"))
    return actions


def generate_launch_description():
    return LaunchDescription([
        *(DeclareLaunchArgument(name, default_value=default, description=text)
          for name, (default, text) in ARGS.items()),
        OpaqueFunction(function=_start),
    ])
