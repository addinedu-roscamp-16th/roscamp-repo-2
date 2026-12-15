# LiDAR 회피 판단 노드: 실물 입력 확인

`lidar_avoidance`는 12월 14일 Gazebo 시연 코드를 ROS 패키지에 설치한 버전이다. 기본 실행은 **판단 전용**이며 속도 발행자를 만들지 않는다. 카메라·YOLO 사람 감지는 이 노드에 없다. 기존 실물 사람 정지 기능을 대신하지 않는다.

## PC에서 입력 확인

로봇의 기존 bringup과 Nav2가 이미 실행 중인 상태에서, 같은 ROS 도메인과 환경을 사용한다. 이 문서의 명령은 로봇을 재시작하거나 움직이지 않는다.

```bash
source /opt/ros/jazzy/setup.bash
source <workspace>/install/setup.bash
ros2 topic hz /pode1/scan
ros2 topic hz /pode1/odom
ros2 topic echo /pode1/map --once
ros2 topic hz /pode1/tf
ros2 run tf2_ros tf2_echo map rplidar_link --ros-args -r /tf:=/pode1/tf -r /tf_static:=/pode1/tf_static
ros2 launch pode_avoidance lidar_avoidance.launch.py namespace:=pode1
```

실물은 `use_sim_time:=false`가 기본이다. 시뮬은 `use_sim_time:=true`로 실행한다. 노드의 `scan`, `odom`, `map`은 namespace 상대 토픽이며 TF도 로봇별 토픽으로 재매핑한다. `[MAP READY]`와 `[OBSTACLE DECISION]` 로그가 나오는지 확인하고, 고정 벽·새 상자·불확실 판정을 구분해 기록한다. `ZONE_UNAVAILABLE` 인계 요청은 구역 승인 정보가 연결되지 않은 정상 기본 동작이다.

## 움직임을 켜기 전에

`enable_motion:=1`은 별도 명령 선택기가 실제로 설치되고, Nav2 출력을 차단한 뒤 정지를 확인하며, 회피 입력 `cmd_vel_avoid`만 최종 바퀴 명령으로 넘기는 것을 확인한 경우에만 사용한다. launch는 최종 `cmd_vel` 직접 발행을 거부한다. `external_selector_ready:=true`는 그 외부 조건을 운영자가 확인했다는 표시일 뿐 이를 자동 검증하지 않는다. 현재 저장소에는 이 시연 노드용 선택기·제어권 인수 절차가 없으므로 실물 주행 검증은 완료되지 않았다.

실물 적용 전에는 `base_link`와 `rplidar_link`의 설치 방향·오프셋, 발자국, 지도 해상도와 원점, 라이다 3cm 측정 하한, 위치 추정 오차를 확인해야 한다. 국소 탐색의 `LOCAL_PATH`는 전 구간 연속 자세 충돌 검사를 통과했다는 뜻이 아니다. 1.5cm 여유를 실물 통과 허가로 사용하지 않는다.

## 원본 회피 방식 기준

주행 후보 생성·선택, 회전·직진·호 충돌 판정, 재계획·회복은 바탕화면의 `sensor_fusion_space_avoid_v5_6_3 (1).py`와 같은 함수 구현을 사용한다. 지도 분류, 사전 경로 검사, 국소 범위 초과 시 빠른 정지·인계는 원본 앞뒤의 게이트로 남겨 두었다. 원본 충돌 판정의 직사각형과 약 6mm 계산 여유를 복원했으므로, 사전 검사에 쓰는 1.5cm 다각형 여유가 진행 중 계속 보장된다는 뜻은 아니다. 실물 주행 허가는 별도 연속 검증 뒤에 판단한다.

## Gazebo 연동 시 회피 시작·완료

새 장애물의 LiDAR 측정점에서 Nav2 발자국 경계까지의 거리가 **25cm 이하**이면 Nav2에서 회피 노드로 제어권을 넘긴다. 회피 노드는 안전을 확인하며 전진하고, 원본 코드처럼 **LiDAR 측정 거리 15cm 이하**에서 회피 기동을 시작한다. 탐지 확인 중에는 먼저 정지할 수 있고, 사전 경로 검사가 실패하면 회피 없이 인계 정지한다. 실제 제동 가능성은 Gazebo에서 확인해야 한다.

시연용 `/{pode}/avoidance/state` JSON은 회피 시작 시 `AVOIDING`, 동작 후 방향 정렬이 끝나면 `DONE`, 사전 검사·진행 실패 시 `HANDOFF_REQUIRED`를 5Hz로 반복 발행한다. `DONE`은 목적지 도착이 아니다. 이 JSON은 아직 fleet contract에 등록되지 않았으므로 관제와 타입·QoS·제어권 확인 절차를 합의해야 한다.

## 한 대 Gazebo 스위치 시험 (2026-12-15)

`one_pode.launch.py`의 `avoidance_switch`는 기본 `false`다. 시험할 때만 `true`로 켠다. Nav2의 속도는 `cmd_vel_nav`, 회피 속도는 `cmd_vel_avoid`로 분리되고 `drive_selector`만 최종 `cmd_vel`을 낸다. 시작 시 선택기는 STOP이며 FSM이 오도메트리 정지를 확인한 뒤 NAV로 바꾼다. 후보 장애물의 몸체 간격이 25cm 이내면 FSM이 STOP → Nav2 goal 취소 → 회피 PREPARE → AVOID 선택 → START 순서로 진행한다. 회피 기동은 LiDAR 측정 거리 15cm 이하에서 시작한다. `DONE`은 합류점 위치 3cm 이내, 경로 방향 3° 이내, 정지 뒤에만 낸다. 그 뒤 STOP → 회피 STOP → NAV 선택 → 같은 NavigateToPose 목표 재전송을 한다.

```bash
source /opt/ros/jazzy/setup.bash
source <workspace>/install/setup.bash
export ROS_DOMAIN_ID=47 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST RMW_IMPLEMENTATION=rmw_fastrtps_cpp
ros2 launch fleet_gz_sim one_pode.launch.py layout:=v7 obstacles:=v7_corridor_box \
  avoidance_switch:=true avoidance_demo_path:=true keepout:=false gui:=true rviz:=true
# 다른 터미널에서 같은 ROS 환경을 source한 뒤
ros2 run fleet_gz_sim drive_check --layout v7 --plan corridor \
  --laps 1 --retries 0 --timeout 240 --wait-box 120
```

`avoidance_demo_path:=true`는 전역 비용지도의 장애물 층을 시연 동안 끄므로 Nav2가 상자를 미리 우회하지 않는다. 로컬 비용지도와 Nav2 controller의 충돌 검사는 켜져 있고, 25cm 제어권 인계 후 회피 노드가 상자를 맡는다. 현재 허가 다각형·구역 예약과 사람 검출 입력은 미구현이다. 스위치 시험은 `AMR_DEMO_ZONE_APPROVED=1`을 사용한 **격리된 한 대 Gazebo**로 제한한다. 실물에는 이 launch 경로를 사용하지 않는다. 합류점은 보고받은 Nav2 경로에서 장애물과 가장 가까운 점보다 20cm 이상 뒤의 첫 점이다. 경로가 없거나 해당 점이 없으면 회피를 시작하지 않는다. 실제 기동과 합류 가능성은 사용자가 Gazebo에서 확인해야 한다.

새 장애물 확인과 LiDAR 측정 거리 15cm 진입 전 검사는 지도와 TF를 사용한다. 회피 기동이 시작된 뒤에는 매 스캔마다 지도 전체를 다시 쏘지 않고 원본의 LiDAR 기하 충돌 검사로 주행한다. 지도 판정 계산이 명령 유효 시간 0.3초보다 오래 걸려 회전 명령 사이에 정지가 끼는 현상을 막기 위한 처리다. LiDAR·오도메트리 입력이나 속도 명령이 끊기면 기존 watchdog이 0속도를 낸다.

지도 판정 중에도 TF·LiDAR·오도메트리를 받아야 하므로 노드는 3스레드 실행기를 사용한다. `MAP UNAVAILABLE` 경고에는 TF 조회 실패 이유를 함께 기록한다.

FSM은 회피 인계와 기동을 합쳐 최대 150초 기다린다. 시험 도구의 한 이동 시간은 이보다 길어야 하므로 위 명령은 `--timeout 240`을 사용한다. 실패한 국소 회피를 같은 자리에서 자동 반복하지 않도록 이 시험에서는 `--retries 0`을 사용한다.
