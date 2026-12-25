# 운반 2 + 청소 1(RPP) 실물 실행 안내

2026-12-03 실물 판 B(운반 pode1 · pode3, 청소 pode2, v7, 주문 4건 모두 출고)를 돌린 절차와 스크립트입니다.
기본 구성은 청소 로봇 없음 그대로입니다. 아래 설정을 주고 이 폴더의 스크립트를 돌릴 때만 운반 2 + 청소 1이 켜집니다.

| 파일 | 하는 일 |
|---|---|
| `run.conf.example` | 설정 틀. 로봇 주소(`HOSTS`), 청소 로봇(`CLEANER`), 청소 바퀴 수(`CLEAN_MAX_LAPS`), 기록 폴더(`OUT`), PC 작업 공간(`NAV2FLEET_WS_SETUP`) |
| `conf.sh` | source 전용. `CONF=<파일>` 또는 `~/.config/iponic/transport_cleaner.conf`를 읽고, `PROFILE=<파일>`이면 그 다음에 프로필도 읽는다(프로필이 설정 파일보다 앞섬). 환경에 준 값이 두 파일 값보다 앞선다(두 파일에 `대문자_이름=`으로 적힌 모든 키). 프로필이 없거나 틀리면 `robots.sh start` · `fleet.sh`만 멈추고 `robots.sh stop` · `status`는 계속한다 |
| `demo_1214.conf` | 12-14 시연 프로필, 12-15 실물 판 값을 담음(6절) |
| `fleet_params.sh` | source 전용. `fleet.sh`의 판별 params 사본 · 도킹 인자 · 가짜 팔 인자를 정한다 |
| `md5_check.sh REV HOST...` | 로봇에 깔린 9개 패키지 소스와 실행 묶음이 커밋 `REV`와 같은지 본다 |
| `robots.sh start TAG \| stop \| status` | 로봇 셋(또는 운반 1 + 청소 1의 둘)을 PC에서 ssh로 띄우고 내린다. `stop`은 비상 정지에도 쓴다 |
| `fleet.sh` | PC 관제를 띄운다(`TAG=<이름> fleet.sh`). 가짜 central · 팔, PC 도킹 대역 |
| `vision.sh check \| run NS...` | PC에서 로봇마다 카메라 받기 + 검출 노드 + 사람 속도 계산(`track_node`)을 띄운다. `VISION_LINK=1`이면 `fleet.sh`가 부른다 |
| `test_robots.sh` | `robots.sh` · `md5_check.sh` 시험(가짜 ssh, 로봇 · 네트워크 안 씀) |
| `test_fleet.sh` | `fleet.sh` · `fleet_params.sh` 시험(임시 저장소, 가짜 ros2 · fleet_core, ROS 안 씀) |

## 1. 준비

1. 설정: `run.conf.example`을 `~/.config/iponic/transport_cleaner.conf`로 복사하고 로봇 주소를 채웁니다. PC에서 세 로봇에 키로 ssh가 돼야 합니다.
2. 배포: 로봇마다 `tools/real_pode/deploy.sh pinky@<주소>` 뒤 로봇에서 `cd ~/nav2fleet_ws && colcon build --parallel-workers 2 --packages-skip pode_turn_band`, 이어서 `NAV_CTL=tb`를 쓸 로봇이면 `MAKEFLAGS=-j1 colcon build --packages-select pode_turn_band --parallel-workers 1 --cmake-args -DBUILD_TESTING=OFF`(실패해도 첫째와 `NAV_CTL=a3g`는 그대로, 그때는 tb를 쓰지 않음). `MovePlan` 메시지가 생겼으므로 `fleet_interfaces`와 `pode_fsm`이 다시 빌드돼야 합니다.
3. 확인: `md5_check.sh HEAD pinky@<pode1 주소> pinky@<pode2 주소> pinky@<pode3 주소>`가 세 대 모두 "같음"이어야 합니다.
4. PC: 팀 저장소를 `colcon build`한 작업 공간과 디스커버리 서버(`tools/real_pode/discovery_server.sh`, 통신 값은 `tools/real_pode/net.sh`).
5. 시작 자리(v7, 모두 북쪽): 청소 로봇은 집 **P-1**, 운반 로봇 둘은 `HOSTS`에 적은 순서대로 **P-2 · P-3**에 놓습니다. 청소 로봇이 P-1에 없으면 관제가 `CLEAN_NOT_HOME`으로 청소를 시작하지 않습니다.

## 2. 실행

```bash
cd tools/real_pode/transport_cleaner
./robots.sh start 1204_tc_1      # 한 대씩: 청소(P-1) → P-2 → P-3, 앞 로봇이 IDLE이 된 뒤 다음. 로봇마다 bag → start.sh → cpu_log
./robots.sh status               # 세 대 모두 launch · bag · cpu_log "돎"
TAG=1204_tc_1 ./fleet.sh         # 관제. 주문 4건이 20 s부터 20 s 간격으로 들어온다. Ctrl+C로 끝낸다
./robots.sh stop                 # 세 대를 동시에 내린다
./robots.sh status               # 세 대 모두 "없음"인지 확인
```

- `start`는 기본으로 한 대씩 켠다(사용자 규칙 12-06: 로봇은 한 대씩, 앞 로봇이 IDLE이 된 뒤 다음). 순서는 시작 자리 순서(청소 로봇 P-1 → `HOSTS`의 나머지 둘 P-2 · P-3)다. 앞 로봇을 켠 뒤 PC에서 `ros2 topic echo /<로봇>/state --qos-reliability best_effort --once`로 `IDLE`을 읽어야 다음 로봇을 켜므로, `SUPER=1 source tools/real_pode/pc_env.sh`를 한 터미널에서 친다(`ros2`가 없으면 아무 로봇도 켜지 않고 2로 끝난다).
  - `IDLE_TIMEOUT`(기본 90 s) 안에 IDLE이 안 되면 남은 로봇을 켜지 않고 0이 아닌 값으로 끝난다. 켠 로봇은 그대로 둔다(내리려면 `robots.sh stop`).
  - 다음 로봇을 켜기 전에 앞 로봇의 정지 기록을 ssh로 본다. 이 시작 뒤의 정지 기록이 있거나, ssh가 실패하거나, `logs`를 읽지 못하면 남은 로봇을 켜지 않는다.
  - `PARALLEL=1 ./robots.sh start TAG`는 예전처럼 세 대를 동시에, 상태 확인 없이 켠다. `stop`은 그대로 세 대를 동시에 내린다.
  - `LOC_TRUST=0 ./robots.sh start TAG`는 세 대 모두 시작 자리 확인(`loc_trust`, 12-07부터 기본 켬)을 끈다. ssh는 PC 환경 변수를 넘기지 않으므로 robots.sh가 로봇의 `start.sh` 명령 앞에 붙인다. `0` · `1` · 빈 값 말고는 아무 로봇도 켜지 않고 2로 끝난다.
  - 로봇 둘(12-14): `HOSTS`(또는 `fleet.sh`의 `ROBOTS`)에 둘만 적으면 청소 로봇은 P-1, 다른 하나는 P-2에 선다. `fleet.sh`의 시나리오(`real_three_orders`)는 둘일 때도 주문 4건을 20 s부터 넣는다.
  - `BAG_COSTMAP=1 ./robots.sh start TAG`는 로봇마다 bag에 전역 · 지역 costmap(`costmap` · `costmap_updates`)을 더한다(`demo_1214.conf`에 켬). ssh가 PC 환경 변수를 넘기지 않으므로 로봇 `bag_record.sh` 명령 앞에 붙이고, 로봇 `bag_record.sh`가 그 변수를 쓰지 않으면 아무 로봇도 켜지 않는다. `0` · `1` · 빈 값 말고는 2로 끝난다.
  - 청소 로봇(`CLEANER`)은 Nav2 goal 길 유지(`pode_plan_keep`)를 끈 채 뜬다(12-12 사용자 결정): robots.sh가 그 로봇의 `start.sh` 명령 앞에만 `PLAN_KEEP=0`을 붙인다. 운반 로봇 둘은 그대로 켬. 시뮬에서 청소 로봇이 같은 goal을 다시 보냈을 때 56 s 전에 지킨 길이 돌아와 진열대 모서리에 닿았다(`results/2026-12-12/cartq_view/README.md`, 브랜치 `feat/rotate-safe-2026-12-10`). 청소 로봇도 켜려면 `CLEANER_PLAN_KEEP=1 ./robots.sh start TAG`(설정 파일에도 적을 수 있고 명령행 값이 앞선다). `0` · `1` · 빈 값 말고는 아무 로봇도 켜지 않고 2로 끝난다.
  - 앞 로봇을 확인한 뒤 다음 로봇의 시작이 닿기 전(ssh 한 번 사이)에 그 로봇에 정지가 먼저 닿아도, 이 시작은 정지보다 먼저 부른 것이라 출발하지 않는다(정지 기록 규칙).
  - 남은 빈틈: 정지 기록 확인이 원격에서 `CLEAR`를 찍은 뒤 ssh가 0이 아닌 값으로 끝나도 진행한다(`CLEAR`는 기록을 읽은 뒤에만 찍는다).
- 관제를 띄우기 전에 세 대가 모두 IDLE이고 위치 추정이 섰는지 봅니다(RViz: `../rviz_pc.sh`). 자리가 어긋났으면 `/<로봇>/initialpose`로 다시 맞춥니다.
- 로봇은 세 대 모두 `DOCK_STUB=1`로 뜨고, 관제는 `dock_wait_robots`에 세 대를 모두 넣습니다. 청소 로봇을 빼면 관제가 그 로봇의 보고를 버립니다(`ROBOT_NOT_REPORTING`).
- 청소 로봇은 운반 로봇과 같은 `start.sh`로 뜹니다(RPP, FollowWall 꺼짐). 다른 점은 길 유지를 끈 것(`PLAN_KEEP=0`, 위)뿐이고, 청소 여부는 관제의 `cleaners` 인자로 정해집니다.
- 관제를 내리면 로봇은 `HEARTBEAT_LOST`로 섭니다(정해진 동작).
- 관제를 켤 때 운반 로봇은 대기 자리(P-n)에서 15 cm 안에 있어야 합니다. 벗어나 있거나 10 s 안에 위치를 보고하지 않으면 관제 로그에 `basket check ['pode1']`이 찍히고 그 로봇은 일을 받지 않습니다. 바구니가 빈 것을 눈으로 보고 다시 넣습니다: `ros2 service call /fleet/reinstate fleet_interfaces/srv/Reinstate "{robot_id: pode1, basket: EMPTY, request_id: hand-pode1-1}"`. `request_id`는 부를 때마다 바꿉니다. 앞에 쓴 값이면 명령을 새로 처리하지 않고 앞의 답만 돌려줍니다.

## 3. 켜지는 것

| 항목 | 값 |
|---|---|
| 관제 실행 | `pc.launch.py use_fake:=true use_sim_clock:=false fake_robots:=none robots:="<셋>" cleaners:=<청소 로봇> map_file:=v7 scenario:=real_three_orders monitor:=false dock_wait_robots:="<셋>"` |
| 관제 파라미터 | 기본 `fleet_params.yaml`에서 `clean_max_laps`를 `CLEAN_MAX_LAPS`(기본 1)로 바꾼 사본을 판마다 `OUT`에 만든다. 1이면 청소 로봇이 한 바퀴 뒤 집에 선다. 원본에 `dock_front` 키가 있으면 `false`로 쓴다. 그 밖의 키는 6절 스위치를 줄 때만 |
| 비키기 | `clean_band_from_plan: true`(기본). 운반 로봇이 보고한 경로(`/{pode}/move_plan`)로 청소 로봇이 비킬 띠를 그린다 |
| 로봇 실행 | `DOCK_STUB=1 PEER_ROBOTS=<셋> ./start.sh <이름> <x> <y> 1.5708` |

## 4. 기록

- PC(`OUT`, 기본 `~/iponic_runs/transport_cleaner`): `fleet_<TAG>.jsonl`(관제 기록), `fleet_params_<TAG>.yaml`, `run_<TAG>.log`, `result_<TAG>/`.
- 로봇(`~/nav2fleet_real`): `bags/<TAG>`, `logs/cpu_<TAG>.csv`, `logs/launch_*.log`.

## 5. 알아 둘 것

- `robots.sh stop`은 로봇마다 먼저 바로 내리고, 진행 중인 시작이 끝나기를 기다린 뒤(최대 120 s) 한 번 더 내립니다. 그 사이에 기다리던 시작 가운데 `stop`보다 먼저 부른 것은 출발하지 않습니다. `stop`보다 나중에 부른 `start`는 새 시작이라 출발할 수 있습니다(아래 "새 `start`는 `stop`이 돌아온 뒤에 부릅니다").
- `robots.sh stop` 뒤에는 반드시 `robots.sh status`로 세 대가 모두 내려갔는지 확인합니다. 잠금 대기를 넘겨 `stop`이 실패하면 진행 중이던 시작이 잠시 남을 수 있습니다.
- `start`와 `stop`의 순서는 PC 시계로 그 명령을 부른 때로 정합니다. 로봇의 `logs/estop.log`에 `stop`이 부른 때가 한 줄씩 쌓이고(지우지 않음), `start`는 자기가 부른 때 이후의 정지 기록이 있으면 출발하지 않습니다. 약속은 이렇습니다. `stop`이 성공(끝 코드 0)으로 돌아오면 그 전에 부른 시작은 모두 내려가 있고 그 뒤에 다시 뜨지 않습니다. `stop`이 도는 동안에는 시작이 잠깐 스택을 띄울 수 있습니다(바퀴는 관제 goal이 있어야 움직입니다). `stop`의 ssh가 늦어 `start`의 확인을 모두 지난 뒤에 닿으면 그 `start`는 출발했다가 `stop`이 닿을 때 내려갑니다(물리적으로 막을 수 없습니다). 정지 뒤에 부른 `start`는 새 시작입니다. 같은 PC에서 부를 때만 맞습니다(PC 둘이면 시계 차이만큼 어긋날 수 있습니다). 급할 때는 로봇의 전원 스위치가 먼저입니다.
- 새 `start`는 `stop`이 돌아온 뒤에 부릅니다. `stop`이 아직 도는 중(첫 내리기 뒤 잠금을 기다리는 동안)에 부른 `start`는 `stop`의 두 번째 내리기에 내려갈 수 있고, 그 `start`가 성공을 돌려준 뒤일 수도 있습니다(정지가 이기는 쪽이라 이 동작은 그대로 둡니다).
- `stop`이 실패(0이 아닌 끝 코드)로 돌아오면(정지 기록 쓰기 실패 · 시작 잠금 시간 초과 등) 위 보장은 없습니다. 파일이 없고 기록도 못 남긴 채 `start`가 bag 단계에서 120 s 넘게 잡혀 있으면 그 `start`가 나중에 출발할 수 있습니다. 이때는 로봇을 들어 올리고 전원을 끕니다.
- 시계를 뒤로 돌려 `start`가 계속 출발하지 않으면 로봇의 `logs/estop.log`를 지웁니다. 지우기 전에 PC에서 `robots.sh` 프로세스가 하나도 없음(`pgrep -f robots.sh`)을 확인합니다. 늦게 닿을 `start`가 남아 있으면 지운 뒤 출발할 수 있습니다.
- `robots.sh start`가 실패하면 먼저 뜬 로봇과 bag이 남아 있을 수 있습니다. 바로 `robots.sh stop`으로 세 대를 내리고 `status`로 확인한 뒤 다시 시작합니다.
- `fleet.sh`가 파라미터 확인에서 멈추면 빈 `fleet_<TAG>.jsonl`이 남습니다. `TAG`를 바꿔 다시 띄웁니다.
- `cpu_log.py` 실행이나 `logs/cpu.pid` 기록이 실패해도 `start`는 성공으로 끝납니다. `status`에서 cpu_log가 "없음"이면 그 판의 CPU 기록이 없습니다.
- `stop.sh` 뒤에 `joint_state_publisher`가 남는 일이 있었습니다. 남았으면 PID를 확인해 그 PID만 끕니다.
- 같은 `TAG`의 관제 기록이 있으면 `fleet.sh`가 시작하지 않습니다. 판마다 `TAG`를 바꿉니다.

### 알려진 문제 (12-16)

- **청소 로봇이 장애물에 닿을 수 있다.** 실물 na6 2바퀴째에 pode2가 중앙 통로 장애물에 왼쪽과 왼쪽 뒤를 한 번 닿았다(`results/2026-12-16/real_1216/README.md`). 기억한 구간을 잘라 낸 뒤의 줄 시작점(D49)이 물체에 가까웠고(추정), 그리로 가는 청소 Nav2 goal은 RPP가 따라가서 몸을 돌릴 때 옆과 뒤의 틈을 보지 않는다. 후속은 D51이다. 급하면 `CLEAN_AVOID_REMEMBER=false`로 끌 수 있지만, 그러면 접촉이 없어지는지는 확인하지 않았다.
- **pode3은 바퀴로 계산한 회전과 실제 회전이 다르다.** 급행에서 벽에 끼었고, WORK 도킹의 90도 돌기가 바퀴로는 89도인데 라이다로는 67도 · 49도였다(pode1은 86 ~ 88도). 원인은 확인하지 않았다. pode3을 운반 로봇으로 쓸 때는 급행과 WORK 도킹을 지켜본다.

## 6. 월요일 시연 프로필(demo_1214.conf)

12-14(월) 실물 시연(운반 2 + 청소 1)의 설정을 한 파일에 모았습니다. 새 키를 하나도 주지 않으면 `robots.sh` · `fleet.sh`는 이 프로필을 넣기 전과 같은 명령을 냅니다(`BASE_REV=a3b81e005`를 주고 `test_robots.sh` · `test_fleet.sh`를 돌리면 앞뒤를 비교합니다). 팀 기본 파일(`fleet_params.yaml`)은 바꾸지 않고 판마다 사본만 바꿉니다.

```bash
# 저장소 맨 위에서. 한 줄만 바꿀 때는 명령행에 준다(명령행 > 프로필 > 설정 파일)
PROFILE=tools/real_pode/transport_cleaner/demo_1214.conf tools/real_pode/transport_cleaner/robots.sh start <TAG>
PROFILE=tools/real_pode/transport_cleaner/demo_1214.conf TAG=<TAG> tools/real_pode/transport_cleaner/fleet.sh
NAV_CTL=rpp PROFILE=tools/real_pode/transport_cleaner/demo_1214.conf tools/real_pode/transport_cleaner/robots.sh start <TAG>
```

| 키 | 시연 값 | 한 줄 대안 | 왜 |
|---|---|---|---|
| `DOCK_MODE` (관제) | `node` (12-15) | `wait` (PC 대역) | 지금 도킹 서버는 PC 대역 `dock_wait_robots`뿐. `node`(`dock_node_robots`, 팀 `pode_dock`의 `dock.launch.py`)는 `DOCK_FRONT=true`가 있어야 한다. `ALLOW_DOCK_NODE=1`은 도킹 노드가 들어간 묶음인지 사람이 확인하게 하려는 안전장치로 남겼다 |
| `DOCK_FRONT` (관제) | `true` (12-15, `DOCK_MODE=node` · `ALLOW_DOCK_NODE=1`과 함께) | `false` (`DOCK_MODE=wait`) | 대역은 주차 Dock(P-x)을 중단시켜 로봇이 격리된다. 원본에 `dock_front` 키가 있으면 비었을 때도 `false`로 쓰고, 없으면 파일을 그대로 둔다 |
| `ALLOW_DOCK_NODE` (관제) | `1` (12-15) | 비움(`DOCK_MODE=node`를 거절) | 팀 `pode_dock`이 들어온 뒤에만 `node`를 받는 안전장치 |
| `CLEAN_DOCK` (관제) | `true` (12-15) | `false` · 비움(원본 `clean_home_dock` 그대로) | 청소 로봇도 집 칸(P-1)에 마커 도킹으로 들어간다. `true`는 `DOCK_MODE=node`일 때만, 원본에 키가 없으면 거절. 팀 키트(`dee75d3b0`)에서 옮김 |
| `CLEAN_ROUTE_LEGS` (관제) | `true` (12-15) | `false` · 비움 | `clean_route_legs`: 청소 로봇이 집으로 가는 다리를 지도 노드 길로 쥐고 Nav2 goal로 간다. `true` · `false`만, 키가 없으면 거절 |
| `CLEAN_SKIP_PARKED` (관제) | `true` (12-15) | `false` · 비움 | `clean_skip_parked`: 줄을 막는 운반 로봇이 주문 없이 주차해 있으면 기다리지 않고 그 줄을 넘긴다. `true` · `false`만, 키가 없으면 거절. 끌 때는 `CLEAN_TRIM_PARKED=false`도 함께 준다(아니면 관제가 거절). |
| `CLEAN_NAV2_AVOID` (관제) | `true` (12-16) | `false` · 비움 | `clean_nav2_avoid`: 청소 줄 위 물체 너머와, 물체가 막은 다음 줄 시작까지 Nav2 goal로 간다. `CLEAN_AVOID=true`와 함께만(아니면 관제가 거절). 헤드리스 결과는 `results/2026-12-16/clean_nav2_avoid/`, Gazebo는 아직 안 봄. 12-16 실물 na6에서 켜고 돌렸다(`results/2026-12-16/real_1216`) |
| `CLEAN_TRIM_PARKED` (관제) | `true` (12-16) | `false` · 비움 | `clean_trim_parked`: 주차한 운반 로봇에 걸리는 줄을 통째로 넘기지 않고 걸리는 끝만 다음 바퀴로 남긴다. `CLEAN_SKIP_PARKED=true`와 함께만(아니면 관제가 거절). 헤드리스 합격(`results/2026-12-16/clean_trim_parked/`), 주문이 이어질 때의 지연 · Gazebo는 아직 안 봄. 12-16 실물 na6에서 켜고 돌렸다(`results/2026-12-16/real_1216`) |
| `CLEAN_AVOID_REMEMBER` (관제) | `true` (12-16) | `false` · 비움 | `clean_avoid_remember`: 물체 때문에 건너뛴 청소 구간을 바퀴 끝에 다시 보냈는데 또 막히면 기억하고, 다음 바퀴부터는 그 구간을 뺀 줄을 보낸다. 물건을 치워도 관제를 다시 띄우거나 청소 로봇을 reinstate하기 전에는 그 구간을 닦지 않는다. `CLEAN_AVOID=true`와 함께만(아니면 관제가 거절). 헤드리스 기록은 `results/2026-12-16/clean_avoid_remember/`, Gazebo는 아직 안 봄. 12-16 실물 na6에서 켜고 돌렸다(`results/2026-12-16/real_1216`) |
| `CLEAN_AVOID_NEAR_SHELF` (관제) | 없음(끔) | `true` · `false` · 비움 | `clean_avoid_near_shelf`: 진열대 · 벽 · 금지 구역에서 7 cm 안의 칸도, 지도와 라이다가 어긋나는 크기(4 cm, 진열대 서쪽 5 cm) 밖에 5장 잇달아 찍히면 물체로 센다. `CLEAN_AVOID=true`와 함께만(아래 셋도 같다. 아니면 관제가 거절). 네 스위치의 기록은 `results/2026-12-17/clean_avoid_fix2/`, 실물은 아직 안 봄 |
| `CLEAN_AVOID_EDGE` (관제) | 없음(끔) | `true` · `false` · 비움 | `clean_avoid_edge`: 가장자리 다리도 앞 막힘을 보고, 물체가 있으면 물러났다가 한 번만 더 간다. `CLEAN_EDGE_EVERY=0`이면 아무 효과가 없다 |
| `CLEAN_AVOID_HOLD` (관제) | 없음(끔) | `true` · `false` · 비움 | `clean_avoid_hold`: 운반 로봇 30 cm 경계 밖에서 안으로 옮겨 찍힌 물체 칸도 이어서 물체로 본다 |
| `CLEAN_AVOID_SWEEP` (관제) | 없음(끔) | `true` · `false` · 비움 | `clean_avoid_sweep`: 비키기 다리의 앞 막힘 검사가 검사 자리(2.5 cm 간격) 사이에 쓸린 몸까지 본다 |
| `CLEAN_PRIVATE_LEAVE` (관제) | 없음(끔) | `true` · `false` · 비움 | `clean_private_leave`: 공유 구역이 아닌 지점(W · W_X · O · O_X)에서 멀어지는 청소 다리는 그 지점 때문에 거절하지 않는다 |
| `CLEAN_PRIVATE_GOAL_M` (관제) | `0` (끔) | `0` · 0.18 이상의 실수(m) · 비움 | `clean_private_goal_m`: 청소 로봇이 설 자리(줄 시작 · 끝, 비켜 설 자리)를 그런 지점에서 이 거리보다 멀리 둔다. 줄은 그 안에 드는 부분을 안 닦는다 |
| `CLEAN_SHARE` (관제) | 없음(끔) | `true` · `false` · 비움 | `clean_share`: 넓은 곳 줄에서 앞 띠 0.30 m만 쥐고 운반 로봇 옆을 지나간다(results/2026-12-17/clean_small/d13) |
| `CLEAN_NO_PREWAIT` (관제) | 없음(끔) | `true` · `false` · 비움 | `clean_no_prewait`: 청소 줄을 운반 로봇이 쥔 지점 · 앞길 · base 때문에 미리 막지 않는다. 운반 로봇이 설 자리(Q1 · Q2 · O_IN · 도크 앞)와 정해진 길로 곧 지날 구간은 전처럼 비워 두고, 0.30 m 안으로 다가오면 비킨다. 판정 기록은 개인 저장소 가지 `exp/clean-no-prewait2-2026-12-18`의 `results/2026-12-18/clean_no_prewait2/README.md` |
| `CLEAN_YIELD_FAST` (관제) | 없음(끔) | `true` · `false` · 비움 | `clean_yield_fast`: 청소 로봇이 비킬 자리를 찾을 때 후보마다 길을 다듬지 않고 고른 하나만 다듬는다. 한 번 찾는 데 `clean_yield_budget_s`(0.3 s)를 넘기면 그만 찾고 집으로 간다(관제가 최대 9.79 s 멈춘 것, results/2026-12-18/yield_stall) |
| `CLEAN_CLOSE_ON_POSE` (관제) | 없음(끔) | `true` · `false` · 비움 | `clean_close_on_pose`: 운반 로봇이 다가오는지를 그 로봇의 새 자세가 들어온 차례에만 다시 판단한다(보냈다 세웠다 되풀이, results/2026-12-18/yield_stall) |
| `CLEAN_CLOSE_MARGIN_M` (관제) | `0` (여유 없음) | 0 이상의 실수(m) · 비움 | `clean_close_margin_m`: `clean_close_on_pose`로 세운 뒤 0.30 m + 이 값 밖으로 멀어지거나, 가장 가까웠던 때보다 이 값만큼 멀어지거나, 상대 goal이 없어야 다시 보낸다(results/2026-12-18/clean_fixes) |
| `CLEAN_CLOSE_SKIP_DOCK` (관제) | 없음(끔) | `true` · `false` · 비움 | `clean_close_skip_dock`: 도킹 중인 운반 로봇은 다가오는 로봇으로 보지 않아 옆 줄을 끊지 않는다. 0.30 m 안에서 남은 길이 그 로봇이나 들어갈 도크에 닿을 때만 선다(results/2026-12-23/clean_close_dock) |
| `START_SETTLE_S` (관제) | `0` (바로 출발) | 0 이상의 실수(s) · 비움 | `start_settle_s`: 관제를 켠 뒤 로봇마다 자세 보고가 이만큼 끊기지 않고 이어져야 첫 goal을 보낸다. 30 s가 지나면 알리고 보낸다(results/2026-12-23/clean_close_dock) |
| `JOIN_GAP_S` | `0` | 0 이상의 정수(s) | 검출 노드를 띄운 뒤 관제를 띄우기까지 기다리는 시간. 로봇에 한꺼번에 붙지 않게 한다 |
| `ESTOP_STUB` (PC) | 비움(끔) | `0` · `1` | 관제는 `/safety/estop` 값을 받기 전에는 로봇에 goal을 보내지 않는다. `1`이면 `fleet.sh`가 비상정지 대역(`estop` 패키지 `estop_stub`, `active=false` 한 번)을 함께 띄운다. 진짜 estop 노드가 없는 판(가짜 팔 판)에서만 쓴다. 대역을 쓰는 판에서는 관제 화면의 비상정지가 듣지 않으니 `robots.sh stop`으로 멈춘다 |
| `CLEAN_HOME_MEET` (관제) | 없음(끔) | `true` · `false` · 비움 | `clean_home_meet`: 청소 로봇이 집으로 가는 다리에서도 운반 로봇을 만나면 선다. 남이 예약한 지점 둘레에서는 서지 않고, 만남이 10 s 넘게 이어지면 다시 집으로 간다. `CLEAN_CLOSE_ON_POSE`와 함께 켠다(없으면 집 가는 다리를 0.2 s마다 보냈다 거둔다, results/2026-12-18/clean_fixes) |
| `CLEAN_CONFLICT_SKIP_START` (관제) | 없음(끔) | `true` · `false` · 비움 | `clean_conflict_skip_start`: "곁에 선 로봇" 검사에서 다리 첫 점(청소 로봇 자기 자리)이 이미 0.18 m 안이면 첫 점은 빼고, 그 로봇에서 멀어지는 다리인지로 본다(results/2026-12-18/clean_fixes) |
| `CLEAN_REJOIN_CHECK` (관제) | 없음(끔) | `true` · `false` · 비움 | `clean_rejoin_check`: 우회 · 줄 시작 가기 · 바퀴 끝 다시 시도를 보내기 전에 복귀점 앞 0.20 m를 지금 비용 지도와 앞서 본 물체 칸으로 보고, 막혔거나 남은 줄이 0.10 m 이하면 보내지 않고 건너뜀으로 적는다(results/2026-12-18/clean_fixes) |
| `CLEAN_YIELD_BAND_AHEAD` (관제) | 없음(끔) | `true` · `false` · 비움 | `clean_yield_band_ahead`: 비킬 자리 후보를 거르는 띠를 운반 로봇 남은 길 전체 대신 앞 띠(첫 구간 + 1.0 m)로 줄인다(results/2026-12-18/clean_fixes) |
| `CLEAN_YIELD_MARGIN_ZERO` (관제) | 없음(끔) | `true` · `false` · 비움 | `clean_yield_margin_zero`: 비킬 자리 후보를 거를 때 띠 밖 여유 `clean_yield_margin_m`을 0으로 본다(results/2026-12-18/clean_fixes) |
| `CLEAN_WAIT_NEAR_M` (관제) | `0` (끔) | 0보다 큰 실수(m) · 비움 | `clean_wait_near_m`: 막는 운반 로봇이 이 거리보다 멀면 서지 않고 뒤 빈 줄부터 보낸다. 헤드리스 두 번 미달(기준 5 운반 지연, 다음 판 기준 6 덮은 비율 0.958→0.929)이라 끔. 0 이상의 실수만, 키가 없으면 거절 |
| `ETA_PROFILE` (관제) | `rpp` | `mppi` (실측 뒤) | `eta_profile`. mppi 값은 실물에서 재지 못해(clean leg 19 < 30) 비어 있어 관제가 거절한다. 키트는 `rpp` · `mppi`만 받고 값을 넘기며, `robots.sh start`와 `fleet.sh`가 진짜 `load_params`로 확인해 거절되면 로봇을 켜지 않는다 |
| `CLEAN_EDGE_EVERY` (관제) | `0` (사용자 12-13 23:45: 창 1 가장자리 바퀴 동쪽 끝 벽 고침이 판에서 합격하기 전까지) | `1` (고침이 release에 들어가 스위치를 켠 뒤) | 줄 바퀴 이만큼마다 가장자리 한 바퀴. 실물에서는 처음 돌린다. 실물 키트에서는 가장자리 다리도 RPP가 따라간다(`robots.sh`는 청소 로봇을 `CLEANER=1` 없이 띄우고, `deploy.sh`는 `pode_follow_wall`을 보내지 않는다) |
| `CLEAN_CORNER_R` (관제) | `0` (가장자리 바퀴가 꺼져 있으면 0만 받는다) | `0.12` (가장자리 1로 되돌릴 때) | 가장자리 안쪽 모서리를 원호로. 0 또는 0.10~0.15만. 원본에 `clean_edge_corner_radius_m`가 없으면(창 1 코드가 없는 트리) 거절, 가장자리 바퀴가 0이면 0이 아닌 값은 거절. 0.12는 고정 3 cm 틈 headless로만 확인(Gazebo 통과 N2는 틈 4 cm + 청소 로봇 AMCL 후보, 둘 다 이 트리에 없음) |
| `CLEAN_EDGE_GAP_M` (관제) | 없음(끔) | `0.045` (가장자리 1로 되돌릴 때) | `clean_edge_gap_m`: 가장자리 선에서 몸 옆과 벽 사이 틈. 0 또는 0.03~0.06 |
| `CLEAN_EDGE_END_IN_M` (관제) | 없음(끔) | `0.075` (가장자리 1로 되돌릴 때, 로봇 `AMCL_ALPHA=0.05`와 함께) | `clean_edge_end_in_m`: 남동 모서리 다리 끝점을 벽에서 더 안쪽으로. 0 또는 0.025~0.10. 틈 0.045가 있어야 듣는다(results/2026-12-17/clean_small/d29) |
| `DOCK_EXIT_REPLAN` (관제) | `true` (12-13 Gazebo 2판 합격 뒤 켬) | 비움(끔, 지금까지의 동작) | 켜면 도크 노드 위에서 계획기 출구 다리가 막힌 로봇에게 그 다리만 닫는다. `true` · `false`만, 원본에 `dock_exit_replan` 키가 없으면 거절. 비면 파일 그대로 |
| `KEEPOUT_BACKOUT` (관제) | 비움(끔) | `true` | 켜면 홀에서 도크로 들어가는 정해진 길에서 막힌 로봇이 Nav2 금지 구역 안일 때, 다른 길을 찾기 전에 그 길의 시작 노드까지 되돌아 나온다. `true` · `false`만, 원본에 `keepout_backout` 키가 없으면 거절. 실물은 아직(`results/2026-12-17/keepout_start`) |
| `CLEAN_AVOID` (관제) | `true` (사용자 12-13 23:45 결정, 기본 띠 0.185 m · 건너뛰기 모드) | `false`(끔. 비우면 원본 값 그대로, release 원본은 false) | 켜면 청소 줄 위 물건 앞에서 닿기 전에 멈추고 같은 줄 너머 빈자리로 돌아가 줄을 잇는다(없으면 남은 줄을 건너뜀). `true` · `false`만, 원본에 `clean_avoid` 키가 없으면 거절. 비면 파일 그대로. 창 1 A3 5판에서 clean_avoid 항목은 모두 합격, 판정 불합격 하나는 가장자리 바퀴 동쪽 끝 벽(`results/2026-12-13/clean_avoid_skip`). 끌 때는 `CLEAN_NAV2_AVOID=false CLEAN_AVOID_REMEMBER=false`도 함께 준다(아니면 관제가 거절). |
| `FAKE_ARMS` (관제) | 비움(가짜 팔 셋) | `none` (4단계 실물 팔) | 주면 `fake_arms:=`로 넘긴다. `none` 하나, 또는 `arm_left` · `arm_right` · `arm_ship` 가운데 몇(왼쪽 · 오른쪽은 함께: fill_basket 서버 하나가 둘을 맡는다) |
| `NAV_CTL` (로봇) | `a3g` | `rpp` | 운반 로봇 controller. `rpp` · `a3g` · `a3h1` · `tb`만(`tb`는 `pode_turn_band` 빌드가 있어야) |
| `NAV_PLANNER` (로봇) | 비움(NavFn) | `smac2d` | 운반 로봇 planner. `navfn` · `smac2d`만. **운반 로봇**의 `start.sh` 앞에만 붙인다(`CLEANER_NAV`와 상관없음, 청소 로봇은 NavFn). `smac2d`는 벌점 4.0이고, 로봇에 `nav2_smac_planner`가 깔려 있어야 한다. `real_1217.conf`는 켬 |
| `LOCAL_INFLATION` (로봇) | 비움(지금 값) | `100,0.0875` | local costmap `cost_scaling_factor,inflation_radius` |
| `AISLE_FIRST` (로봇) | `0` (12-16 na6 설정) | `1` (A3g Gazebo 20판 통과, results/2026-12-14/aisle_first_demo) | 운반 로봇 `start.sh`의 통로 먼저 스위치. 로봇에 `pode_aisle_first`가 빌드돼 있어야 하고, 없으면 로봇 `start.sh`가 띄우지 않고 1로 끝난다. `1`일 때만 운반 로봇 명령 앞에 `AISLE_FIRST=1`을 붙이고 청소 로봇에는 붙이지 않는다(`CLEANER_NAV=1`이어도). `0` · `1` 말고는 아무 로봇도 켜기 전에 거절. 로봇 `start.sh`가 이 변수를 쓰지 않으면 `1`일 때 아무 로봇도 켜지 않는다 |
| `KEEP_TIMED` (로봇) | `1` (12-16) | `0` · 비움 | 길 유지 시간 조건(D24, `pode/pode_plan_keep/README.md`). 운반 로봇에 붙고, 길 유지를 끈 청소 로봇에는 붙이지 않는다. bag 재생 `results/2026-12-16/keeper_timed_s8`, 실물 na6 길 바뀜 0번(`results/2026-12-16/real_1216`) |
| `PLAN_FAIL_RETRY` (로봇) | `1` (12-16) | `0` · 비움 | 운반 로봇 `start.sh`의 길 만들기 실패 재시도 스위치. `1`일 때만 운반 로봇 명령 앞에 붙이고 청소 로봇에는 붙이지 않는다. 헤드리스와 bag 재생으로 확인했고(`results/2026-12-16/plan_fail_retry`), 실물 na6에서는 켰지만 쓰인 적이 없다(`results/2026-12-16/real_1216`) |
| `KEEPOUT_ESCAPE` (로봇) | 비움(끔) | `1` | 운반 로봇 `start.sh`의 금지 구역 탈출 스위치. 로봇이 keepout 안에 선 동안만 Nav2가 그 칸들을 막힘 대신 가장 비싼 칸으로 보고 길을 만든다(`KeepoutFilter`의 `override_lethal_cost`). 실물은 아직(`results/2026-12-17/keepout_start`) |
| `RPP_CENTER` (로봇) | `1` (12-16) | `0` · 비움 | 통로 가운데 맞추기(`pode/pode_rpp_center/README.md`). `AISLE_FIRST`처럼 운반 로봇 명령 앞에만 붙이고, 로봇에 `pode_rpp_center`가 빌드돼 있어야 한다. 실물 na6 급행 4번 통과(`results/2026-12-16/real_1216`) |
| `NO_JSP` (로봇) | `1` (12-15 실물 pode3: jsp는 바퀴 · 캐스터 프레임 4개만 내고 한 코어의 16.7 %를 씀) | `0` | 로봇 `start.sh`의 joint_state_publisher 끄기 스위치(`joint_state_publisher:=false`, 제조사 bringup을 jsp만 빼고 펼친다). `1`일 때만 운반 · 청소 로봇 **모두**의 명령 앞에 `NO_JSP=1`을 붙인다. `0` · `1` 말고는 아무 로봇도 켜기 전에 거절. 로봇 `start.sh`가 이 변수를 쓰지 않으면 `1`일 때 아무 로봇도 켜지 않는다 |
| `BAG_COSTMAP` (로봇) | `0` (12-15) | `1` | 켜면 로봇 bag에 costmap을 더한다 |
| `NO_JOINT_STATES` · `POSE_RELAY` · `FSM_LEAN` · `WATCHDOG_CPP` · `NAV_LEAN` (로봇) | 비움(끔) | `1` | CPU 줄이기 스위치(`docs/perf/optimization_plan_1215.md`). 1일 때만 운반 · 청소 로봇 모두의 `start.sh` 앞에 붙인다. `NO_JOINT_STATES=1`은 `NO_JSP=1`과 함께만. 뜻은 `tools/real_pode/README.md` |
| `AMCL_ALPHA` (로봇) | 비움(파일 값) | `0.05` | AMCL `alpha1 ~ 4`. 운반 · 청소 로봇 **모두**의 `start.sh` 앞에 붙인다. 0.05 ~ 0.4만 받고, 아무 로봇도 켜기 전에 PC에서 확인한다. 프로필에는 없으니 명령에 적는다(`results/2026-12-17/loc_ekf_amcl`) |
| `NAV_PROGRESS_S` · `MPPI_REGEN` (로봇) | 비움(파일 값 10 s, 자리만 봄) · 끔 | `3` · `1` | Nav2 진행 검사 시간(2 ~ 10 s, 제자리 회전 0.5 rad도 진행으로 친다)과 MPPI `regenerate_noises`. **운반 로봇**의 `start.sh` 앞에만 붙인다(`CLEANER_NAV`와 상관없음). 진행 검사 값은 아무 로봇도 켜기 전에 PC에서 확인한다(`results/2026-12-18/mppi_stuck`) |
| `EKF` (로봇) | 비움(끔) | `1` | 바퀴 odom + 자이로 EKF. 모든 로봇에 붙이고 bag에 `imu_raw`를 더한다. `NO_JSP=1`과 함께만. 실물에서 켜 본 적이 없고, 재생에서 AMCL이 나아지지 않았다(같은 README) |
| `SCAN_DESKEW` (로봇) | 비움(끔) | `1` | 도는 동안 번진 라이다 스캔 펴기(`pode/pode_scan_deskew/README.md`). 모든 로봇에 붙인다. 재생에서 코너 뒤 방향 오차는 줄었지만 자리 오차가 1 mm 늘어 미달이라 꺼 둔다(같은 README) |
| `TRAY_FILTER` (로봇) | 비움(켬) | `0` | 라이다에 찍힌 트레이 기둥을 costmap이 장애물로 보지 않게 지운다(`pode/pode_tray_filter/README.md`). 모든 로봇의 `start.sh` 기본이 켬이고, `0`일 때만 붙인다 |
| `BAG_LEAN` (로봇) | 비움(끔) | `1` | 로봇 bag에서 `particle_cloud`를 뺀다 |
| `IMU_REC` (로봇) | 비움(끔) | `1` | IMU 녹화(녹화만, 주행에 쓰지 않음). 1일 때만 운반 · 청소 로봇 모두의 `start.sh` 앞에 `IMU_REC=1`, `bag_record.sh` 앞에 `BAG_IMU=1`을 붙이고 `cpu_log`가 IMU 노드도 적는다. IMU 노드가 없거나 점검에서 `no`였던 로봇은 IMU 없이 뜬다. 판 전에 `./robots.sh imu-check`를 로봇마다 한 번(스택이 내려가 있을 때) 친다 |
| `AMCL_REFRESH` (로봇) | 비움(끔) | `1` | 서 있는 동안 AMCL 다시 맞추기(`amcl_refresh`): odom이 1 s 서 있으면 pode_fsm이 `request_nomotion_update`를 2 s마다 불러, 선 로봇도 지금 스캔으로 위치를 다시 맞춘다(시작 자리 확인이 끝난 뒤부터). 1일 때만 운반 · 청소 로봇 모두의 `start.sh` 앞에 붙인다. 로봇의 `pode_fsm` · `start.sh` · `real_pode.launch.py`가 새것이어야 한다(`results/2026-12-18/amcl_refresh`) |
| `POSE_HOLD` (로봇) | 비움(끔) | `1` | 마지막 자세 보내기(`hold_last_pose`): 자세가 낡으면 빈 자세 (0, 0, 0) 대신 마지막 자세를 그때 시각으로 알린다. 1일 때만 운반 · 청소 로봇 모두의 `start.sh` 앞에 붙인다. 로봇의 `pode_fsm` · `start.sh` · `real_pode.launch.py`가 새것이어야 한다(`results/2026-12-17/pose_hold`) |
| `VISION_LINK` (로봇 · PC) | 비움(끔) | `1` | 비전 연결(`vision_link`): PC의 검출 노드(`pode_vision` `detector`)가 같은 이름 공간에 내는 `vision/detections`를 `pode_fsm`이 받아, 길 위 0.65 m 안 사람 앞에서 합해 3 s까지 서서 기다리고 비키면 이어 간다. 다른 로봇 · 카트 앞에서는 지금 동작 그대로이고 막은 것의 종류만 알린다. 1일 때만 운반 · 청소 로봇 모두의 `start.sh` 앞에 붙인다. `fleet.sh`도 같은 값을 받아 로봇마다 카메라 받기 + 검출 노드를 PC에 띄우고(`vision.sh`, 기록 `vision_<TAG>.log`) 관제가 끝나면 함께 끝낸다. 검출을 띄울 수 없으면(가상환경 · 모델 없음) `fleet.sh`가 시작하지 않는다. 영상 포트를 이미 받는 중이면(도킹용 `camera_rx`) 검출만 띄우는데, 그 `camera_rx`는 공유 메모리가 작아 영상이 절반쯤 빠질 수 있다. 켤 때는 카메라를 따로 띄우지 말고 `fleet.sh`가 띄우게 한다(도킹 노드도 같은 영상을 받는다). 로봇의 영상 송출(`camera_tx.sh`)은 따로 켠다. 팀 `avoid_node`는 함께 띄우지 않는다(같은 토픽을 낸다). 로봇에 `vision_msgs`가 깔려 있어야 한다. 청소 로봇도 3 s를 다 기다린다: 관제는 BLOCKED 4 s(`clean_blocked_s`) 뒤에 줄을 거둔다 |
| `VISION_OFF` (로봇) | 비움 | `"pode3"`처럼 로봇 이름 | `VISION_LINK=1`이어도 적은 로봇에는 붙이지 않는다. 카메라가 사람을 `person`으로 못 알아보는 로봇을 뺄 때 쓴다(검출 노드는 그대로 떠서 기록은 남는다) |
| `VISION_TRACKS` (PC) | 비움(켬) | `0` | `VISION_LINK=1`일 때 사람 속도 계산(`pode_vision` `track_node`, `vision/tracks`)만 끈다. 검출과 다른 launch로 떠서, 못 뜨거나 죽어도 검출과 로봇의 사람 앞 정지는 그대로다(되살리지는 않음). 관제와 로봇은 아직 이 값을 읽지 않고, 로봇마다 TF(`tf`)를 PC가 하나 더 받는다. 새로 빌드하지 않아 `track_node`가 없으면 알리고 검출만 띄운다 |
| `VISION_PYTHON` (PC) | 비움(`~/vision_venv/bin/python3`) | 파이썬 경로 | 검출 노드를 돌릴 파이썬. `ultralytics`가 깔린 가상환경(만드는 법은 `pode/pode_vision/README.md` 1절) |
| `FSM_WATCH` (로봇) | 비움(끔) | `1` | `pode_fsm` 교착 감시(`fsm_watch`): 감시 프로그램에는 heartbeat가 오는데 `pode_fsm`만 5 s 넘게 못 받으면, 로봇이 선 것을 확인하고 모든 스레드 위치를 로봇의 `logs/fsm_hang`에 남긴 뒤 `pode_fsm`만 다시 띄운다. 관제에는 `FSM_RESTARTED` 사건으로 알린다. 1일 때만 운반 · 청소 로봇 모두의 `start.sh` 앞에 붙인다. 로봇의 `pode_fsm` · `start.sh` · `real_pode.launch.py`가 새것이어야 한다 |

- 로봇 쪽 `NAV_*` · `LOCAL_INFLATION` · `AISLE_FIRST` · `NO_JSP`는 ssh가 PC 환경 변수를 넘기지 않으므로 `robots.sh`가 로봇 `start.sh` 명령 앞에 붙인다(`LOC_TRUST`와 같은 방식). 값은 아무 로봇도 켜기 전에 PC에서 확인하고, 틀리면 2로 끝난다. 고른 값은 시작 줄에 찍힌다(`fleet.sh`도 params · 도킹 · 가짜 팔을 시작 줄에 찍는다).
- `NAV_CTL` · `LOCAL_INFLATION`은 기본으로 운반 로봇만 받고, 청소 로봇은 `CLEANER_NAV=1`일 때만 같이 받는다(창 3의 스위치는 운반 주행용이고 청소 로봇은 줄 · 가장자리를 RPP로 따라간다). `NAV_PLANNER`는 `CLEANER_NAV=1`이어도 **운반 로봇만** 받는다.
- `robots.sh start`는 아무 로봇도 켜기 전에 두 가지를 먼저 본다. (1) 관제 params: `fleet.sh`와 같은 키로 사본을 임시로 만들어 보고, `fleet.sh`가 거절할 판이면 2로 끝난다. (관제 params 확인에는 진짜 `load_params`도 들어간다: 값이 비어 있는 ETA 프로필처럼 관제가 거절할 값이면 로봇을 켜지 않는다. `fleet_core`를 못 읽으면 `ETA_PROFILE`를 줬을 때만 멈춘다.) (2) 주행 스위치: 넘길 로봇마다 ssh 한 번씩(동시에) 로봇 `start.sh`의 주석 아닌 줄이 그 변수를 펼치는지(`$NAV_CTL` · `${NAV_CTL...}`) 보고, 한 대라도 없으면(스위치가 없는 묶음, 지금 main) 아무 로봇도 켜지 않는다. 시작할 때도 같은 확인을 한 번 더 한다.
- 시연 전에 창 3 브랜치가 들어간 묶음을 배포한다. 마찬가지로 `CLEAN_CORNER_R`은 창 1 코드가 들어간 트리에서만 받는다(지금 main에서는 프로필 그대로면 `robots.sh start`도 `fleet.sh`도 거절).
- `robots.sh stop` · `status`는 프로필을 읽지 않는다(주소는 설정 파일 · 환경). 프로필이 깨져도 비상 정지가 닿는 로봇은 바뀌지 않는다.
- `fleet.sh`는 모든 확인(진짜 `load_params` 포함)을 지난 뒤에만 기록 파일과 params 사본을 만든다. 거절된 판은 같은 `TAG`로 다시 띄울 수 있다. `TAG`는 설정 · 프로필을 읽은 뒤에 확인한다.
- 이 트리에 없는 것: 사람 모형 새 동작(꺼짐), 회전 안전 3회차.
- 알려진 한계: 스위치 확인은 `start.sh` 글자만 본다. 따옴표 안이나 줄 끝 주석에 `$NAV_CTL`이 적혀 있으면 실제로 쓰지 않아도 통과한다.
- 알려진 한계: 거절된 `fleet.sh` 판도 `run_<TAG>.log`는 남긴다(기록 · params는 없어 같은 `TAG`로 다시 띄울 수 있다).

도킹 사실(12-12):
- 팀 `pode_dock`에 `dock.launch.py`가 들어갔다(integ/demo-1215, 팀 #67). `dock_node_robots:=...`는 그 노드를 띄우고, 이 트리에 없으면 launch가 `dock.launch.py not found`로 멈춘다. 로봇 `DOCK_STUB=1`은 키트가 그대로 둔다.
- 카메라 수신(`vision.launch.py`)과 로봇별 `udp_port` · 보정 파일 값은 `feat/pode-vision-s2`에 있고 dev에는 아직 없다(2026-12-16). 들어오면, 수신은 `$IPONIC_REPO/config/robots.yaml`에서 로봇별 `udp_port` · 보정 파일을 읽는다. 키트는 카메라를 띄우지 않지만 따로 띄울 때 `IPONIC_REPO`가 이 저장소를 가리켜야 한다.
- PC 대역(`dock_wait_robots`, fake_robots real_dock_wait_node)은 기다린 뒤 자세가 0.15 m 안인지만 보고, 주차 Dock("P-x")은 도킹 자리가 아니라서 중단시킨다.
- 그래서 `dock_front: false`(주차는 보통 nav goal, W · O 도킹만 대역)로 둔다. 팀 dev 동기화 뒤 `fleet_params.yaml`에 `dock_front: true`(시뮬 기본)가 들어와도 `fleet.sh`가 사본에서 끈다.
