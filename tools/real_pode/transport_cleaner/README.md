# 운반 2 + 청소 1(RPP) 실물 실행 안내

2026-12-03 실물 판 B(운반 pode1 · pode3, 청소 pode2, v7, 주문 4건 모두 출고)를 돌린 절차와 스크립트입니다.
기본 구성은 청소 로봇 없음 그대로입니다. 아래 설정을 주고 이 폴더의 스크립트를 돌릴 때만 운반 2 + 청소 1이 켜집니다.

| 파일 | 하는 일 |
|---|---|
| `run.conf.example` | 설정 틀. 로봇 주소(`HOSTS`), 청소 로봇(`CLEANER`), 청소 바퀴 수(`CLEAN_MAX_LAPS`), 기록 폴더(`OUT`), PC 작업 공간(`NAV2FLEET_WS_SETUP`) |
| `conf.sh` | source 전용. `CONF=<파일>` 또는 `~/.config/iponic/transport_cleaner.conf`를 읽는다. 환경에 준 값이 파일 값보다 앞선다 |
| `md5_check.sh REV HOST...` | 로봇에 깔린 9개 패키지 소스와 실행 묶음이 커밋 `REV`와 같은지 본다 |
| `robots.sh start TAG \| stop \| status` | 로봇 셋을 PC에서 ssh로 띄우고 내린다. `stop`은 비상 정지에도 쓴다 |
| `fleet.sh` | PC 관제를 띄운다(`TAG=<이름> fleet.sh`). 가짜 central · 팔, PC 도킹 대역 |
| `test_robots.sh` | `robots.sh` · `md5_check.sh` 시험(가짜 ssh, 로봇 · 네트워크 안 씀) |

## 1. 준비

1. 설정: `run.conf.example`을 `~/.config/iponic/transport_cleaner.conf`로 복사하고 로봇 주소를 채웁니다. PC에서 세 로봇에 키로 ssh가 돼야 합니다.
2. 배포: 로봇마다 `tools/real_pode/deploy.sh pinky@<주소>` 뒤 로봇에서 `cd ~/nav2fleet_ws && colcon build --parallel-workers 2`. `MovePlan` 메시지가 생겼으므로 `fleet_interfaces`와 `pode_fsm`이 다시 빌드돼야 합니다.
3. 확인: `md5_check.sh HEAD pinky@<pode1 주소> pinky@<pode2 주소> pinky@<pode3 주소>`가 세 대 모두 "같음"이어야 합니다.
4. PC: 팀 저장소를 `colcon build`한 작업 공간과 디스커버리 서버(`tools/real_pode/discovery_server.sh`, 통신 값은 `tools/real_pode/net.sh`).
5. 시작 자리(v7, 모두 북쪽): 청소 로봇은 집 **P-1**, 운반 로봇 둘은 `HOSTS`에 적은 순서대로 **P-2 · P-3**에 놓습니다. 청소 로봇이 P-1에 없으면 관제가 `CLEAN_NOT_HOME`으로 청소를 시작하지 않습니다.

## 2. 실행

```bash
cd tools/real_pode/transport_cleaner
./robots.sh start 1204_tc_1      # 로봇마다 bag → start.sh(DOCK_STUB=1, PEER_ROBOTS 셋) → cpu_log
./robots.sh status               # 세 대 모두 launch · bag · cpu_log "돎"
TAG=1204_tc_1 ./fleet.sh         # 관제. 주문 4건이 20 s부터 20 s 간격으로 들어온다. Ctrl+C로 끝낸다
./robots.sh stop                 # 세 대를 동시에 내린다
./robots.sh status               # 세 대 모두 "없음"인지 확인
```

- 관제를 띄우기 전에 세 대가 모두 IDLE이고 위치 추정이 섰는지 봅니다(RViz: `../rviz_pc.sh`). 자리가 어긋났으면 `/<로봇>/initialpose`로 다시 맞춥니다.
- 로봇은 세 대 모두 `DOCK_STUB=1`로 뜨고, 관제는 `dock_wait_robots`에 세 대를 모두 넣습니다. 청소 로봇을 빼면 관제가 그 로봇의 보고를 버립니다(`ROBOT_NOT_REPORTING`).
- 청소 로봇은 운반 로봇과 같은 `start.sh`로 뜹니다(RPP, FollowWall 꺼짐). 청소 여부는 관제의 `cleaners` 인자로만 정해집니다.
- 관제를 내리면 로봇은 `HEARTBEAT_LOST`로 섭니다(정해진 동작).

## 3. 켜지는 것

| 항목 | 값 |
|---|---|
| 관제 실행 | `pc.launch.py use_fake:=true use_sim_clock:=false fake_robots:=none robots:="<셋>" cleaners:=<청소 로봇> map_file:=v7 scenario:=real_three_orders monitor:=false dock_wait_robots:="<셋>"` |
| 관제 파라미터 | 기본 `fleet_params.yaml`에서 `clean_max_laps`만 `CLEAN_MAX_LAPS`(기본 1)로 바꾼 사본을 판마다 `OUT`에 만든다. 1이면 청소 로봇이 한 바퀴 뒤 집에 선다 |
| 비키기 | `clean_band_from_plan: true`(기본). 운반 로봇이 보고한 경로(`/{pode}/move_plan`)로 청소 로봇이 비킬 띠를 그린다 |
| 로봇 실행 | `DOCK_STUB=1 PEER_ROBOTS=<셋> ./start.sh <이름> <x> <y> 1.5708` |

## 4. 기록

- PC(`OUT`, 기본 `~/iponic_runs/transport_cleaner`): `fleet_<TAG>.jsonl`(관제 기록), `fleet_params_<TAG>.yaml`, `run_<TAG>.log`, `result_<TAG>/`.
- 로봇(`~/nav2fleet_real`): `bags/<TAG>`, `logs/cpu_<TAG>.csv`, `logs/launch_*.log`.

## 5. 알아 둘 것

- `robots.sh stop`은 로봇마다 먼저 바로 내리고, 진행 중인 시작이 끝나기를 기다린 뒤(최대 120 s) 한 번 더 내립니다. 그 사이에 기다리던 시작은 출발하지 않습니다.
- `robots.sh stop` 뒤에는 반드시 `robots.sh status`로 세 대가 모두 내려갔는지 확인합니다. `stop`이 끝난 뒤에 로봇에 닿은 `start`는 새 시작으로 보고 출발하고, 잠금 대기를 넘겨 `stop`이 실패하면 진행 중이던 시작이 잠시 남을 수 있습니다.
- `robots.sh`는 한 사람이 한 터미널에서만 돌립니다. `start`와 `stop`을 여러 곳에서 겹쳐 돌리면(시작 둘 이상과 정지가 같은 순간에 로봇에 닿으면) 정지 뒤에 출발하는 시작이 생길 수 있습니다. 급할 때는 로봇의 전원 스위치가 먼저입니다.
- `robots.sh start`가 실패하면 먼저 뜬 로봇과 bag이 남아 있을 수 있습니다. 바로 `robots.sh stop`으로 세 대를 내리고 `status`로 확인한 뒤 다시 시작합니다.
- `fleet.sh`가 파라미터 확인에서 멈추면 빈 `fleet_<TAG>.jsonl`이 남습니다. `TAG`를 바꿔 다시 띄웁니다.
- `cpu_log.py` 실행이나 `logs/cpu.pid` 기록이 실패해도 `start`는 성공으로 끝납니다. `status`에서 cpu_log가 "없음"이면 그 판의 CPU 기록이 없습니다.
- `stop.sh` 뒤에 `joint_state_publisher`가 남는 일이 있었습니다. 남았으면 PID를 확인해 그 PID만 끕니다.
- 같은 `TAG`의 관제 기록이 있으면 `fleet.sh`가 시작하지 않습니다. 판마다 `TAG`를 바꿉니다.
