# pode_fsm

Pode 한 대의 이동·도킹 명령을 받아 Nav2로 넘기고 상태를 보고한다. Pode Pi에서 namespace `/{pode}`로 돈다.

- 액션 서버: `move_to` (`MoveTo`), `dock` (`Dock`), `retreat` (`Retreat`, 제안. Pode 계약 3절 10번). 이름과 QoS는 `interfaces/fleet_interfaces/contract.yaml`에서 읽는다.
- 발행: `state` (`RobotState`, 5 Hz, 변할 때만이 아니라 계속)
- 구독: `/fleet/heartbeat`(계약의 HEARTBEAT QoS), `odom`(속도), `local_costmap/costmap`(BLOCKED 판단), `/fleet/robots`(로봇단 교착 처리에서 다른 로봇의 위치와 `priority`, 계약 0.13-draft)
- Nav2: `move_to`의 `mode`가 `follow_path`(비면 같다)면 controller의 `follow_path`(`FollowPath`)를, `nav_goal`이면 bt_navigator의 `navigate_to_pose`(`NavigateToPose`)를 부른다(계약 0.11-draft 제안).
- 계약 판 번호: 0.8~0.13-draft는 예전 개인 저장소의 번호이고, 지금은 팀 contract.yaml의 판(0.7)을 따른다.
- 위치: TF `map` → `base_footprint`(AMCL). `pose_timeout_s`(1 s)보다 오래된 TF는 위치를 모르는 것으로 친다.

레인 그래프는 모른다. `pc/*`를 import하지 않는다(계약은 `pode_fsm/contract.py`가 직접 읽는다). 지킬 약속은 `docs/구현_약속.md`, `docs/Pode_계약.md`, Drive `Pode_FSM_Nav2_구현_안내_2026-11-07.md`.

## 구조

| 파일 | 하는 일 |
|---|---|
| `pode_fsm/core.py` | 판단. ROS를 모르고 입력을 받아 명령(`SendPath`, `CancelNav`, `Finish`)을 돌려준다 |
| `pode_fsm/nav_goal.py` | mode `nav_goal`의 명령(`SendNavGoal`, `CancelNavGoal`), 보낸 NavigateToPose 기록, 진전·BLOCKED 판단 |
| `pode_fsm/nav_moves.py` | `PodeFsm`이 물려받는 nav_goal 부분과 Nav2 서버 사이 바꾸기(앞 움직임이 끝난 뒤 보낸다) |
| `pode_fsm/local_yield.py` | 로봇단 교착 처리(추가 지시서 3의 7-4)의 순수 판단: 앞을 막은 로봇(`blocking_peer`), 누가 물러나나(`yields_to`), 곧게 얼마나(`straight_back_m`), 지나온 길(`extend_trail`), `/fleet/robots` 줄 바꾸기(`peers_from`) |
| `pode_fsm/yield_moves.py`, `yield_nav.py` | `PodeFsm`이 물려받는 로봇단 교착 처리의 순서(기다림 → 낮은 쪽만 물러남 → 다시 감 → BLOCKED). 고정 경로 쪽과 nav_goal 쪽 |
| `pode_fsm/recovery.py` | 자가 복구(로봇단 교착 처리를 끈 때)와 두 처리가 같이 쓰는 후진 감시 |
| `pode_fsm/results.py` | 상태·결과 이름과 `Finish`(core가 다시 내보낸다) |
| `pode_fsm/order_queue.py` | order 모델(제안)의 조각 줄: 이음 조건 넷, 같은 방식 조각 합치기 |
| `pode_fsm/order_fsm.py` | `OrderFsm`(`PodeFsm`을 물려받음): order goal을 조각마다 core 움직임으로 풀고 base 끝에서 선다. 노드는 이것을 쓴다 |
| `pode_fsm/order_check.py`, `order_markers.py` | horizon 미리 검사(지도 밖, keepout), 표시 선(base 실선, horizon 점선) |
| `pode_fsm/order_ros.py` | order 칸 바꾸기, 지도·마스크 구독, `order_markers` 발행 |
| `pode_fsm/node.py` | ROS와 잇기만 한다(액션 서버, FollowPath 클라이언트, TF, 토픽) |
| `pode_fsm/follow_watch.py` | FollowPath 명령 유실(H1 · H2) 감지. 수락 · 첫 피드백 · 결과 시각만 본다 |
| `pode_fsm/nav_goal_ros.py` | NavigateToPose 액션 클라이언트(보내기, feedback, 취소, 잃은 결과) |
| `pode_fsm/hang.py`, `hang_watch.py` | `pode_fsm` 교착 감시(기본 끔). 판정 · heartbeat 기록 파일 · 다시 띄우기 표, 따로 도는 감시 프로그램 `pode_fsm_watch` |
| `pode_fsm/geometry.py` | 레인 폴리라인을 0.05 m 간격 경로로 펼치기, 위치 투영, 남은 선 |
| `pode_fsm/costmap.py` | local costmap에서 경로 앞 물체 찾기 |
| `pode_fsm/contract.py` | 계약 파일에서 이름과 QoS 읽기 |

## 동작

| 상황 | 동작 | 근거 |
|---|---|---|
| `move_to`, path 있음 | 로봇 위치를 path에 투영해 가장 가까운 점부터 끝까지 0.05 m 간격으로 펼쳐 FollowPath로 보낸다. 마지막 점의 방향은 `target_pose.theta` | 안내 1절, 계약 2절, 전달사항 6.1 |
| `move_to`, path 비어 있음 | 지금 자리에서 `target_pose`까지 곧은 선을 FollowPath로 보낸다 | 전달사항 2.3(두 모드 모두) |
| 실행 중 새 `move_to` | 이전 목표는 `CANCELED`로 끝내고, FollowPath는 **취소하지 않고** 새 경로를 바로 보낸다. 로봇은 서지 않는다 | 안내 2.1, R6 |
| path가 로봇에서 0.15 m 넘게 떨어짐 | 따라가지 않고 `PATH_NOT_CONNECTED`로 실패. 이전 목표도 끝나므로 선다 | 안내 2.2, R20 |
| 취소 | FollowPath를 취소해 세우고 `CANCELED`로 끝낸다 | R7 |
| Nav2 성공 | 목표에서 0.15 m 안일 때만 성공. 멀면 남은 경로를 다시 보낸다(3번까지) | R4, 전달사항 6.1 goal_done |
| 경로 끝 0.15 m 안 | 0.5 s마다 남은 경로를 다시 보낸다 | R13 |
| Nav2 실패, 앞에 물체 없음 | `NAV_ABORTED` | R8 |
| FollowPath 명령 유실(2026-12-03) | 수락된 FollowPath가 `follow_lost_detect_s`(1.0 s) 동안 피드백도 결과도 없으면 H2(로봇이 일부러 취소한 goal은 빼고), 로봇이 살아 있는 FollowPath를 취소한 뒤 0.5 s 안에 다음 FollowPath가 피드백 없이 ABORTED면 H1. WARN `FOLLOW_LOST_H1 seq=<n>`·`FOLLOW_LOST_H2 seq=<n>`와 `RobotState.detail` `NAV_CMD_LOST H1 seq=<n>`·`NAV_CMD_LOST H2 seq=<n>`(3 s)로 기록만 한다. `follow_watch_s`(기본 0 = 끔)를 켜면 H2인 지금 goal(이동, 지나온 길 물러나기)을 취소 없이 같은 남은 경로로 다시 보내고, 한 목표에 `follow_resend_max`(2)번을 넘으면 실패한 FollowPath와 같은 길로 간다 | 개인 저장소 roscamp-pode-drive의 `docs/followpath_cancel_race_criteria_2026-12-03.md` 1절 |
| FollowPath 거절 | 남은 FollowPath를 모두 취소해 세우고 `NAV_ABORTED`. 교체 때 앞 것을 취소하지 않으므로 앞 것이 아직 달릴 수 있다 | 안내 2.1 |
| 이동 중 1 s 서 있고 경로 앞 0.5 m 안에 물체 | `BLOCKED`. Nav2가 물체 때문에 멈춰도 바로 끝내지 않고, 물체가 1 s 안 보이면 끄고 남은 경로를 다시 보낸다. 막힌 채 `block_timeout_s`(90 s, 제안)가 지나면 `TIMEOUT`(Nav2가 goal을 쥐고 있으면 세운다). 관제가 막힘 10 s(`blocked_mark_s`)에 goal을 먼저 취소하므로 관제가 취소하지 못했을 때의 마지막 안전장치다. 취소된 뒤에도 물체가 있으면 `BLOCKED` | 계약 4절, R9 |
| 목표 실행 중 heartbeat·목표 수락이 1.5 s 없음 | 끊긴 지 1.5 s에 FollowPath를 취소해 정지 명령을 내고(제동 거리는 별도) `HEARTBEAT_LOST`로 끝낸다. 벽시계로 잰다 | R10, 계약 3절 5번 |
| 비상정지(`estop_required:=true`일 때) | `/safety/estop`(EStop, LATCHED)의 `active=true`를 받으면 tick을 기다리지 않고 Nav2 goal을 취소하고, 하던 목표와 주문을 `ESTOP`으로 끝내고, 강제 값을 지운다. `active=false`를 받기 전(켜진 뒤 값을 모를 때 포함)에는 상태가 `ESTOP`이고 이동 · 물러나기 · 도킹 목표, `force`(`CLEAR` 포함), `charge_end`를 `ESTOP`으로 거절한다. `set_mode` · `set_lock`은 받는다. 풀리면 멈추기 전 쉼 상태로 돌아가고 끝낸 일은 이어 하지 않는다. 자세를 믿을 수 없으면 `detail`에 `LOCALIZING`을 적는다. 기본은 `false`(신호를 보지 않음)이고, 값은 시작 로그에 남는다 | contract 1.10, IR-72 |
| 모드를 받기 전 | 이동 · 도킹 목표는 받은 뒤 바로 `MODE_MISMATCH`로 끝내고 하던 일은 건드리지 않는다. 물러나기는 받는다. 비상정지 확인이 먼저다 | IR-72 |
| 강제 입력 `nav_fail` = 횟수(시험 모드만) | 출발할 수 있는 새 이동을 움직이지 않고 `NAV_ABORTED`로 끝내며 하나씩 센다. 주문 갱신 · 도킹 · 물러나기 · 이동 조각이 없는 주문은 세지 않는다. 0이 되면 키가 빠진다 | RQ-F5 |
| 강제 입력 `ERROR` = 사유(시험 모드만) | 상태 `ERROR`, `detail` `FORCED <사유>`를 먼저 알리고 서서 하던 목표를 `NAV_ABORTED`로 끝낸다. `CLEAR`하면 쉼 상태로 돌아가고 끝낸 목표는 이어 하지 않는다. 가짜 Pode는 바퀴만 멈추고 목표는 관제가 취소할 때까지 열어 둔다 | RQ-F5 |
| 위치를 모름 | `LOCALIZING`. 이때 온 목표는 `NAV_ABORTED`. 실행 중에 위치를 잃으면 FollowPath를 취소해 세우고 `NAV_ABORTED` | 계약 3절 6번 |
| 자세가 `pose_timeout_s`(1.0 s)보다 낡았는데 아직 LOCALIZING이 아님(낡은 때부터 다음 제어 박자까지) | `pose`를 비우고(0, 0, 0) `stamp`는 현재 시각. `hold_last_pose`(기본 끔, 키트 `POSE_HOLD=1`)를 켜면 마지막 자세를 그 자세의 시각으로 보낸다. 켜고 끔과 상관없이 5 s에 한 번 `stale pose` 경고를 찍는다 | `results/2026-12-17/pose_hold` |
| 시작 뒤 Nav2 `follow_path`·`navigate_to_pose` 서버가 아직 안 보이거나, 보여도 Nav2가 아직 active가 아님(`lifecycle_manager_navigation/is_active`, 파라미터 `nav_active_service`. configure만 끝난 서버는 goal을 거절한다) | `LOCALIZING`. 이때 온 목표는 `NAV_UNAVAILABLE`. 한 번 준비되면 다시 보지 않는다 | 계약 3절 6번 |
| 보낼 때 서버가 없음(FollowPath, NavigateToPose, 물러나기의 BackUp) | 세우고 `NAV_UNAVAILABLE`. 관제는 시도로 세지 않고 다시 보낸다 | 계약 3절 6번 |
| `retreat`(제안) | 이동을 먼저 끝내고(`CANCELED`) FollowPath 결과가 오고 로봇이 선 뒤 물러난다. path가 비면 Nav2 BackUp으로 곧게, 있으면 그 경로를 후진 controller `reverse_controller_id`(기본 `FollowPathReverse`)로 따른다. 결과 reason은 `backup.reason_of` | Pode 계약 3절 10번 |
| `move_to`, mode `nav_goal`(제안) | `target_pose`로 NavigateToPose를 보낸다. `path`, `final_goal`은 쓰지 않는다. feedback은 Nav2의 `distance_remaining`(첫 경로 전에는 곧은 거리). 성공은 0.15 m 안일 때만이고, 실패는 `NAV_ABORTED`. 모르는 mode는 `NAV_ABORTED` | 계약 2절(0.11-draft) |
| nav_goal 중 진전 없음 | `blocked_after_s`(10 s, 0.12까지 5 s) 동안 `nav_progress_m`(0.05 m) 이상 움직이지 않으면 `BLOCKED`. 이 시계에서 제자리 회전은 진전이 아니다. 로봇단 교착 처리(섬 1 s, 대기 풀기, 재주행 판정)는 한쪽으로 꾸준히 돈 회전을 진행으로 친다(`nav_turn_one_way` 기본 켬, 반 바퀴까지, 처음 센 때부터 `nav_turn_window_s` 4 s 안, 2026-12-02). 끄면 2026-11-14 규칙(움직인 뒤 4 s 안의 회전이 섬만 미룸)이다. goal은 그대로 두고, 그만큼 움직이면 `MOVING`. 로봇단 교착 처리를 켜면 그 전에 아래 줄이 앞선다. BT의 복구는 지도 지우기와 Wait뿐이다 | 계약 4절(0.11-draft, 0.13-draft) |
| 물체 앞에 섬(로봇단 교착 처리, `local_yield` 기본 켬) | 두 모드 모두: `RECOVERING`(`local_yield=wait`)으로 `local_wait_s`(2 s) 기다린다. 앞을 막은 것이 `/fleet/robots`의 다른 로봇이고 내 `(priority, robot_id)`가 더 작으면 지금 목표에서 지나온 길 안에서 `local_backup_m`(0.10 m)까지 물러나고(`backup`) 다시 간다(`retry`). 아니면, 또는 다시 막히면 `BLOCKED`. 선 때부터 `blocked_after_s` 안에 `BLOCKED`. 한 자리에서 한 번. 끄면 아래 자가 복구(0.12까지) | 계약 4절(0.13-draft), 추가 지시서 3의 7-4 |
| 길 위 사람(비전 연결, `vision_link` 기본 끔, 키트 `VISION_LINK=1`) | `vision/detections`(PC의 `pode_vision` 검출 노드, `Detection3DArray`, `base_footprint` 기준)의 class_id `person`이 지금 달리는 길 위 `person_stop_m`(0.65 m) 안이면 Nav2를 멈추고 `BLOCKED`(그 자리와 종류를 실음)로 서서 기다린다. 길은 고정 경로면 그 경로(옆 0.12 m), nav_goal이면 `move_plan_source_topic`의 Nav2 길(옆 0.27 m)이고, Nav2 길이 아직 없으면 판단하지 않는다. `person_clear_s`(0.5 s) 동안 안 보이고 그 자리에 라이다(costmap)도 아무것도 없으면 이어 간다(카메라는 앞 62°만 봐서, 시야 밖으로 나간 것과 비킨 것을 라이다로 가린다). 기다린 합이 `person_wait_s`(3 s)를 넘으면(서 있는 동안 상대가 바뀌어도 이어서 센다) 남은 길을 다시 보내고 지금 막힘 흐름에 맡기며, 그때 길 위에 있던 상대는 5 s 동안 안 보일 때까지 다시 기다려 주지 않는다. `robot` · `object` · `unknown`은 이 판단에 쓰지 않는다(다른 로봇은 관제 구역 잠금과 다른 로봇 층이 다룬다). 검출이 `vision_stale_s`(1 s) 끊기면(`camera_lost` · `scan_lost` 포함) 이 줄은 쉬고 라이다만 본다 | `results/2026-12-17/vision_link` |
| `BLOCKED`의 `obstacle_kind` | 막은 자리(costmap)에서 0.15 m 안의 검출 종류(`person` · `robot` · `object`). `vision_link`가 꺼졌거나 검출이 없거나 끊기면 `unknown` | `results/2026-12-17/vision_link` |
| 다른 Nav2 서버로 바꿈 | NavigateToPose가 도는 중 follow_path `move_to`·`retreat`·`dock`, 또는 FollowPath·BackUp이 도는 중 nav_goal `move_to`: 앞 것을 취소하고 결과가 오고 바퀴가 선 뒤(3 s까지, 넘으면 `TIMEOUT`) 보낸다. nav_goal끼리는 서지 않고 바꾼다 | 계약 3절 1번(0.11-draft) |
| `move_to`, `order_id` 있음(제안) | base 조각을 차례로 달리고 base 끝에서 선다. horizon이 있으면 `waiting_at_base_end`로 update를 기다리고, 없으면 성공. update는 이음 조건 넷이 맞으면 이전 goal을 `SUPERSEDED`로 넘겨받고, 틀리면 새 goal만 `ORDER_UPDATE_REJECTED: <이유>`. 같은 controller의 닿는 follow_path는 한 경로로, nav_goal끼리는 서지 않고 바꾼다. heartbeat가 끊기면 `comm_loss_policy`가 `stop`(기본)이면 바로 서고, `base_end`이면 base 끝까지 가서 서고 `HEARTBEAT_LOST`. `order_id`가 비면 위 줄들 그대로 | 계약 2절 order 모델, 3절 11번(0.11-draft) |
| `dock` | **pode_dock이 아직 없어** 이동을 멈추고 실패(`success=false`)를 돌려준다. 도킹을 했다고 꾸미지 않는다 | — |

"물체"는 local costmap 값이 99(INSCRIBED) 이상인 칸이다. Nav2 local costmap은 `always_send_full_costmap: true`여야 한다.

## 실행

```bash
ros2 launch pode_fsm pode_fsm.launch.py namespace:=pode1
# 관제 없이 손으로 시험할 때는 heartbeat_timeout_s:=0
```

Gazebo에서 Pode 한 대를 Nav2와 함께 돌리는 방법은 `sim/fleet_gz_sim/README.md`.

### 동작 없음(설계 4.5, 임시)

```bash
ros2 launch pode_fsm pode_fsm.launch.py namespace:=pode1 no_motion:=true \
    initial_x:=0.12 initial_y:=0.10 initial_yaw:=1.5708
```

`no_motion:=true`(기본 `false`)면 Nav2 없이 혼자 돈다. FSM은 그대로 두고 Nav2 액션만 대역(`no_motion.py`)으로 바꾼다:
move_to는 `no_motion_move_s`(2.0 s), retreat은 `no_motion_retreat_s`(2.0 s), dock은 `no_motion_dock_s`(3.0 s) 뒤 성공하고,
자세는 그때 목표로 한 번에 옮긴다. check_clear는 늘 `clear`, 상태는 기본 5 Hz, heartbeat가 1.5 s 끊기면 하던 목표를
`HEARTBEAT_LOST`로 끝내고 선다. 실주행으로 돌아가면 `no_motion`을 빼면 된다(코드는 `TODO(no-motion)`).

- 도킹은 거리를 보지 않고 성공한다. `dock_id`가 `no_motion_dock_ids`(기본 `WORK`, `OUTBOUND`)에 없으면 경고 로그만 남긴다.
  pode_fsm은 지도 좌표를 모른다.
- 실물 로봇에서는 `NO_MOTION=1 ~/nav2fleet_real/start.sh pode2`로 띄운다. 로봇별 시작 자리(P-1~P-3)는 `start.sh`에만 있다.

### 교착 감시와 복구(`fsm_watch`, 기본 끔)

통신 라이브러리(Fast DDS [#6502](https://github.com/eProsima/Fast-DDS/issues/6502))의 교착에 걸리면 `pode_fsm`은 꺼지지 않은 채
아무 메시지도 받지 못한다. `fsm_watch:=true`(실물은 `FSM_WATCH=1`)면 다른 프로세스 `pode_fsm_watch`가 이것을 가려 되살린다.

1. `pode_fsm`은 heartbeat를 받을 때마다 받은 때를 `/dev/shm/pode_fsm_<uid>_<도메인>_<로봇>`에 적는다. DDS를 거치지 않는다.
2. 감시에는 heartbeat가 오는데 `pode_fsm`은 `lost_s`(5 s) 넘게 못 받으면 교착이다. 감시도 못 받으면 통신 두절이므로 아무것도 하지 않는다.
   끊겼다 다시 이어진 뒤에는 `after_gap_s`(30 s)를 기다린다. 한 번도 못 받은 `pode_fsm`은 판정하지 않는다.
   한번 교착으로 판정하면 `pode_fsm`이 heartbeat를 받을 때까지 판정을 풀지 않고, 감시 쪽이 끊긴 동안만 쉰다(이어지면 `lost_s`를 다시 본다).
3. Nav2에 남은 목표를 모두 취소하고(`follow_path` · `navigate_to_pose` · `backup`), 셋 모두에 남은 목표가 없고 odom으로 1 s 넘게
   서 있는 것을 확인할 때까지 기다린다. 확인되지 않으면 되살리지 않고 10 s마다 오류를 남긴다.
   판정한 뒤 감시의 통신이 끊겼다 이어지면 끊기기 전에 물은 취소의 답은 버리고, 다시 물어 새 답을 받은 뒤에만 다음 단계로 간다.
4. 모든 스레드의 위치를 `fsm_hang_dir`(실물은 `logs/fsm_hang`)에 남긴다: `gdb.txt`(gdb가 있을 때), `threads.txt`, `info.json`.
5. `pode_fsm`만 끄고(SIGKILL), launch가 같은 명령으로 다시 띄운다. 감시가 끈 것만 다시 띄우고 다른 이유로 꺼진 것은 그대로 둔다.
   600 s 안에 3번까지만 한다. 실물 `real_pode.launch.py`는 프로세스가 하나라도 끝나면 모두 내리지만, 감시가 끈 `pode_fsm`과 감시 자신은 뺀다.
6. 새 `pode_fsm`은 시작 자리 검사를 다시 하되 AMCL을 주차 자리로 옮기지 않는다(길 위에서 다시 떴으므로). 새 `boot_id`로 뜨고, `RobotState.detail`에 `FSM_RESTARTED ...`를 싣는다. 관제는 이것을 WARN 사건
   `FSM_RESTARTED`로 남긴다. `contract.yaml`은 그대로다.

로봇이 서는 것은 이 기능이 아니라 원래 있던 heartbeat 1.5 s 끊김 정지가 한다. 감시도 같은 라이브러리를 쓰므로 감시가 교착에 걸리면
되살리지 못한다(잘못 끄지는 않는다). 교착 자체를 없애려면 라이브러리를 고쳐야 한다.

## 시험

```bash
cd pode/pode_fsm && python3 -m pytest -q test   # ROS가 없으면 ROS 시험은 건너뛴다
```

ROS 시험은 `ROS_DOMAIN_ID`(6 아님)와 `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST`가 있어야 돈다. Nav2 대신 `test/fake_nav.py`(FollowPath를 받아 TF·odom을 내는 가짜 controller)를 쓴다. `test_ros_matches_fake_pode.py`는 같은 목표 순서에 FakePode와 결과·상태 값이 같은지 본다(PATH_NOT_CONNECTED와 dock은 차이가 알려져 있어 비교하지 않는다).
