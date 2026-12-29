# pode_nav_config

Pode 한 대의 Nav2 설정(파라미터, BT, launch, RViz). Pode Pi에서 namespace `/{pode}`로 돈다. 지킬 약속은 Drive `Pode_FSM_Nav2_구현_안내_2026-11-07.md`와 `Pode_제어파트_전달사항_2026-11-06`(R4, R12~R17)이다.

| 파일 | 내용 |
|---|---|
| `params/nav2_params.yaml` | 제조사 `pinky_navigation` 설정(pinky_pro 014a09f) 위에 전달사항의 nav2_overrides 값을 덮었다. 바꾼 줄마다 이유가 있다 |
| `bt/navigate_to_pose_w_replanning_and_recovery_goal.xml` | `navigate_to_pose`용 BT(MoveTo mode `nav_goal`, 계약 0.11-draft, 기준(사용자)). Jazzy 기본 BT를 옮기고 controller를 `FollowPathGoal`로 바꿨다. 1 Hz 재계획. 복구는 지도 지우기와 Wait뿐이다: Spin과 BackUp은 뺐다(추가 지시서 3의 7-4, 기준(사용자)). 물러나기는 `pode_fsm`의 로봇단 교착 처리만 한다 |
| `bt/..._goal_keep.xml` | 길 유지 갈래(기본, `plan_keep`이 켜져 있으면 launch가 고른다). 기본 트리와 다른 곳은 `ComputePathToPose`의 `server_name="compute_path_keep"`, `server_timeout="1000"`뿐이다: 계획 요청이 길 유지 노드(`pode_plan_keep`)를 거친다. 새 경로가 길이가 비슷한 다른 길일 뿐이고 지금 길이 막히지 않았으면(전역 비용 지도에서 NavFn이 지나가지 못하는 칸, 값 99 이상이 없으면) 지금 길을 이어 쓴다 |
| `bt/..._goal_replan_3s.xml` | 다시 계획 주기 갈래(시험 중, `bt_xml`로 직접 준다). 기본 트리와 다른 곳은 `RateController`가 3초에 한 번인 것뿐이다 |
| `params/keepout.yaml` | keepout 덧붙임(기준(사용자)). `keepout_mask`가 있을 때만 launch가 덧붙인다: global costmap의 keepout 필터와 두 서버 설정 |
| 회피 패키지(`avoidance_package`, 기본 `pode_avoidance`) | 회피 담당의 설정(추가 지시서 3의 7-1)은 그 패키지의 `params/avoidance.yaml`이다. 키는 `follow_path_goal`(`FollowPathGoal` 컨트롤러 안의 값), `vision_obstacles`(비전 관측원의 값), `peer_layer`(peer 층) 셋뿐이다. 다른 키가 있으면 launch가 뜨지 않고 시험이 실패한다. 회피 쪽 노드는 그 패키지의 `launch/avoidance.launch.py`가 띄운다. 나머지 설정은 사용자의 것이고 `nav2_params.yaml`에 있다 |
| `launch/pode_nav_params.py` | 두 파일을 모으는 순수 함수(`with_avoidance`, `with_peers`, `foreign_keys`). ROS 없이 돈다 |
| `launch/nav2.launch.py` | 지도 서버 둘, AMCL, controller, planner, behavior, bt_navigator, lifecycle manager 둘. `keepout_mask`가 있으면 keepout 마스크 서버, 필터 정보 서버, 그 lifecycle manager를 더한다. `plan_keep`(기본 true, 11-26부터)이 켜져 있으면 길 유지 노드 `plan_keep`(`pode_plan_keep`)을 프로세스로 띄우고(`respawn`) 행동 트리를 `_keep` 갈래로 바꾼다. `plan_keep_node:=false`면 노드는 띄우지 않는다(다른 프로세스가 `compute_path_keep`을 낼 때. Gazebo 세 대는 `sim_stand_in` 안). `plan_keep_timed:=true`면 길 유지 노드에 시간 조건(막힘 `hold_s` · 되돌아감 `return_s` · 막힌 자리 `memory_s`, 기본 꺼짐, `pode/pode_plan_keep/README.md`)을 켠다(늦게 띄우는 노드도 같다). `bt_xml`을 주면 그 트리를 쓴다. 켜는 순서: `plan_keep`이 켜져 있으면 주행 쪽 lifecycle manager는 autostart 없이 뜨고, launch 안의 `StartAfterServer`(`launch/start_order.py`)가 `compute_path_keep` 서버를 본 뒤에 켠다(bt_navigator가 트리를 읽다 `Error loading XML`로 실패하지 않게). `bt_after_plan_keep:=false`면 예전 순서다. 시험용 `plan_keep_delay_s`는 길 유지 노드를 늦게 띄운다 |
| `rviz/pode_nav.rviz` | 지도, 로봇, 라이다, costmap, AMCL 입자, 따라가는 경로. `<robot_namespace>`는 띄울 때 바꾼다 |

## 구성

- 모든 노드가 `/{namespace}` 안에서 돈다. TF는 `/{namespace}/tf`, `/{namespace}/tf_static`이고 프레임 이름(`map`, `odom`, `base_footprint`, `rplidar_link`)에는 접두사가 없다(R17).
- controller_server(`follow_path`, RPP)가 `cmd_vel`로 바로 낸다. controller는 넷이다: `FollowPath`, 잠금 경계 경로용 `FollowPathThrough`, 물러나기 경로용 `FollowPathReverse`(기준(사용자). 0.05 m/s 후진, 제자리 회전 없음), Nav2 goal용 `FollowPathGoal`(기준(사용자). 지금은 `FollowPath`와 같은 RPP, 충돌 검사 켬. 팀원이 MPPI나 DWB로 바꿀 수 있고 이름만 고정이다). 넷 다 늘 뜬다. velocity_smoother와 collision_monitor는 없다. `pode_fsm`이 mode `follow_path`에서는 `follow_path`를 바로 부르고, `nav_goal`에서는 `navigate_to_pose`를 부른다.
- 고정 선(추가지시서3 2-1): `FollowPath`, `FollowPathThrough`, `FollowPathReverse`는 lookahead를 속도에 비례하게 두고(0.8초 앞, 0.10~0.25 m. 0.12 m/s에서는 0.10 m, 0.20 m/s에서는 0.16 m. 주행 계획서 6.7) `rotate_to_heading_min_angle`을 0.70 rad로 두었다. Pode FSM이 꺾이는 곳을 반지름 0.10 m 호로 바꿔 보내고, 호에서는 곡률 규칙(`regulated_linear_scaling_min_radius` 0.25 m)이 속도를 0.4배로 낮춰 lookahead가 0.10 m로 돌아오므로 호에서는 제자리 회전을 하지 않는다. `FollowPathGoal`은 바꾸지 않았다. local costmap 발자국은 몸 모양 다각형 14점(몸통과 바퀴, 폭 0.112 m, 회전 중심에서 가장 먼 점 약 0.083 m)이다. global costmap은 마당 NavFn 계획이 바뀌지 않게 옛 정사각형 그대로다(가정).
- 스캔 거르개(추가지시서3 7-2, 기준(사용자)): launch 인자 `narrow_strips`(좁은 띠 사각형 `"x0,y0,x1,y1; ..."`, map 좌표)를 주면 `pode_scan_filter` 노드가 뜨고 `params/scan_filter.yaml`이 덧붙어 두 costmap의 장애물 층이 `scan_filtered`를 읽는다. 띠 안에서 1 cm 지도(`map_fine`)의 벽·진열대에서 `wall_band_m`(기본 0.05, Gazebo 측정으로 고른 값. 지시서 제안은 0.04) 안의 점만 지운다. AMCL은 원래 `scan`을 읽는다. 점은 AMCL 자세로 지도에 놓으므로 띠 폭은 라이다 잡음과 위치 추정 오차를 함께 덮어야 한다. 대가: 띠 안에서 벽에 붙은 띠 폭보다 얇은 물체는 보이지 않는다. 비면(기본) 노드도 덧붙임도 없다. 알려진 한계: 지도(`map_fine`)나 TF가 없거나 지도 원점이 돌아가 있으면(yaw가 0이 아니면, 경고 한 번) 원본 스캔을 그대로 낸다. 더 자주 서는 쪽이라 안전한 쪽이다. 점은 스캔 시각의 TF(0.05 s 기다림, TF는 도우미 노드 `scan_filter_tf`가 따로 도는 스레드로 받음)로 놓고, 그 시각의 TF가 없을 때만 가장 최근 TF를 쓴다. 가장 최근 TF도 스캔 시각과 0.1 s(`MAX_TF_AGE_S`)보다 멀면 거르지 않는다. 유한하고 `range_min`~`range_max` 안의 빔만 보고 inf, NaN, 범위 밖 값은 그대로 둔다. fleet_gz_sim은 경기장 벽에 닿은 띠 변을 `wall_band_m`만큼 벽 너머로 넓히고(벽 면 너머로 잰 점도 지우게), 진열대 끝면마다 끝면을 `wall_band_m`만큼 사방으로 넓힌 상자를 더한다. 대가: 진열대 끝 상자와 벽 너머로 넓힌 띠 안에서는 지도의 벽·진열대 칸에서 5 cm 안에 있는 실제 물체의 면도 지워진다. 거리는 1 cm 격자로 재므로 경계에 몇 mm 오차가 있다. 지운 빔은 inf이고 `scan_filter.yaml`이 두 costmap에 `inf_is_valid: true`를 주므로, Nav2는 그 빔을 `range_max` 끝까지 간 것으로 보고 `raytrace_max_range`(3 m)까지 칸을 지운다(찍지는 않는다. 찍기는 `obstacle_max_range` 2.5 m 안의 점만). 앞서 띠 안에 찍힌 잡음 칸이나 지나간 다른 로봇의 칸이 남지 않게 하려는 것이다(세 대 경기 l3g1). 조건: 라이다 `range_max`가 2.5 m와 3 m보다 넉넉히 커야 한다(시뮬레이션 12 m, 실물 sllidar는 확인하지 않음). 대가: 거른 빔이 지나는 길 위(벽 띠 안)에 선 실제 장애물이나 다른 로봇의 칸, 벽·진열대 너머의 가려진 칸도 지워질 수 있다. 다음 스캔에서 보이는 것은 다시 찍힌다.
- 후진(`FollowPathReverse`)은 `retreat_goal_checker`(위치 0.02 m, 방향은 보지 않음)로 끝난다. 후진은 제자리에서 방향을 고칠 수 없고, 후진은 마당 지점에서 끝나 다음 움직임이 Nav2 goal이기 때문이다(추가 지시서 3의 2-1). pode_fsm 파라미터 `reverse_goal_checker_id`가 이 이름을 쓴다. goal checker가 둘이라 NavigateToPose BT의 FollowPath는 `goal_checker_id="general_goal_checker"`를 적는다.
- 다음 조각이 Nav2 goal인 고정 경로는 `free_heading_goal_checker`(위치 0.05 m, 방향은 보지 않음)로 끝난다(2026-11-16). 끝 방향으로 돌았다가 Nav2 goal 쪽으로 다시 도는 것을 없앤다(O_OUT에서 오른쪽으로 돌고 곧바로 왼쪽으로 돌았다). `pode_fsm`이 order 모델에서 다음 조각(base에 없으면 horizon)을 보고 고른다. order를 끈 MoveTo는 다음 움직임을 모르므로 그대로 끝 방향을 맞춘다. 달리는 도중에 갱신으로 다음 조각의 종류가 바뀌면 같은 경로를 새 checker로 다시 보낸다. `goal_checker_plugins`를 통째로 바꾸는 설정(`nav_overrides`, 따로 둔 `params_file` 사본)에 이 이름이 빠지면 Nav2가 그 FollowPath를 거절하므로, 사본을 쓸 때는 이 checker를 함께 넣거나 `pode_fsm`의 `free_heading_goal_checker_id`를 빈 문자열로 준다(그러면 전처럼 끝 방향을 맞춘다).
- planner는 NavFn이다. global costmap은 footprint_padding 0.01, inflation 0.15 m, 15.0이다. 칸 크기는 StaticLayer가 지도를 따라 v7 기본 2.5 cm, 다른 배치 5 cm다(사용자 결정 2026-11-17, Gazebo 통로 비교. local은 0.15 m, 3.0 그대로). 0.38 m 통로에서도 가운데 칸이 INSCRIBED보다 낮아 길이 나오고 가운데가 가장 싸다. inflation은 장애물 칸 둘레 반경 0.15 m까지만 비용을 주므로 경로가 크게 돌아가지 않는다(옛 0.25 m 벌림은 뺐다). 몸은 INSCRIBED 반지름 0.07 m로 보는데, 뒤 모서리 회전 반지름 0.0845 m보다 작다(`nav2_params.yaml` 주석).
- behavior_server는 `backup`, `wait`를 띄운다(`spin`은 7-4에서 뺐다). `backup`은 `pode_fsm`의 로봇단 교착 처리, 끈 때의 자가 복구, 물러나기가 쓴다.
- keepout(기준(사용자)): `keepout_mask`를 주면 급행과 도크 구역을 global costmap에서 막는다. Nav2 goal 경로(NavFn)만 영향을 받고, FollowPath 셋은 local costmap만 쓰므로 그대로다. 필터는 inflation 뒤에 얹히므로 마스크는 몸 반폭만큼 넓혀 만든다. 마스크는 site 도구가 만든다.
- AMCL은 1 cm 지도(`map_fine`), global costmap은 `map`을 읽는다(R15). v7 기본 `map`은 2.5 cm(`arena_v7_a`), 다른 배치는 5 cm다.
- local costmap은 0.025 m이고 `always_send_full_costmap: true`다. `pode_fsm`이 `local_costmap/costmap`으로 BLOCKED를 판단한다.
- 버전 2를 막지 않으려고 둔 것(안내 3절): planner_server(`compute_path_to_pose`, `is_path_valid`), 전역 costmap의 라이다 층, controller의 `speed_limit` 토픽.
- costmap 층은 Jazzy에서 상대 토픽을 costmap 노드 안으로 풀기 때문에, 파라미터 파일에 `<robot_namespace>/scan`처럼 쓰고 launch가 `/pode1/scan`으로 바꾼다.

## 실행

```bash
M=tools/real_pode/maps   # 실물 키트 지도, v7 배치(1.98 x 0.99 m)
ros2 launch pode_nav_config nav2.launch.py namespace:=pode1 \
    map:=$M/arena_v7_a.yaml map_fine:=$M/arena_v7_fine.yaml \
    keepout_mask:=$M/arena_v7_keepout.yaml \
    initial_x:=0.12 initial_y:=0.10 initial_yaw:=1.5708   # P-1, 북쪽
```

실물 Pode 한 대(제조사 bringup, cmd_vel 감시, pode_fsm, 속도를 낮춘 설정 사본)는 `tools/real_pode/`의 묶음으로 띄운다(그 README).

`keepout_mask:=<마스크.yaml>`(map_server 형식, 막힌 칸이 keepout)을 주면 keepout을 켠다. 비면(기본) 노드와 파라미터가 keepout 전과 같다.

`vision_obstacles:=true`를 주면 비전 장애물 관측원을 더한다. 기본(false)은 노드와 파라미터가 전과 같다. 마스크는 `python3 tools/make_keepout.py --layout v7 --map <지도.yaml>`로 실제 지도에 맞춰 만든다.

`use_composition:=true`를 주면 노드 아홉(keepout이면 열둘)을 컨테이너(`component_container_isolated`) 한 프로세스에 올린다. 한 PC에 Gazebo Pode 여럿을 띄우면 LOCALHOST discovery가 볼 수 있는 프로세스 수(약 32)를 넘기 때문이다. 이름, 파라미터, TF remap은 같고 기본값(false)은 노드마다 프로세스다.

실물 지도는 `tools/real_pode/maps/`에 있다(무엇이 기본인지는 `tools/real_pode/README.md`의 `maps/` 줄). Gazebo 지도와 한 번에 띄우는 방법은 `sim/fleet_gz_sim/README.md`.

## 시험

```bash
cd pode/pode_nav_config && python3 -m pytest -q test   # 설정 값 검사, ROS 필요 없음
```

`test/test_nav2_launch.py`(launch 구성 검사)는 ROS 2와 설치된 이 패키지가 있어야 돌고, 없으면 건너뛴다. `colcon test`로 돌린다.

`params/`의 시작값은 0.33 m 통로 Gazebo 연구에서 온 값이므로 실제 지도에서 다시 맞춘다.
