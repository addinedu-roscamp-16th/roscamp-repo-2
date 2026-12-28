# 주행 관제 · central을 컨테이너로 띄우기

주행 관제(fleet, 실물 Pode마다 도킹 노드 · 영상 받기)와 주문 처리(central)를 docker 컨테이너로 띄웁니다. 이미지 하나(`iponic/fleet:dev`)에 둘을 담고 컨테이너는 따로 둡니다. 이미지 안에서 빌드하므로 호스트 `colcon build`가 필요 없고, 누가 켜도 같은 코드가 돕니다. 비상정지는 브리지 컨테이너에서 뜨고, 이 컨테이너는 `with_estop:=false`로 띄웁니다.

아래 명령은 모두 **저장소 뿌리**에서 칩니다(경로가 상대 경로입니다).

## 평소에는 운영 화면으로

- **운영 화면(`tools/ops/README.md`)에서 켜고 끄는 것이 기본입니다.** 운영 화면이 켜기 전에 아래 검사를 모두 하고, 막히면 까닭을 보여 줍니다: 이미 떠 있는 주행 관제 · central, 브리지 컨테이너의 비상정지가 준비됐는지, 브리지 · central · 주행 관제가 같은 망 · 같은 주소인지, `real`이면 망에 겹치는 다른 주행 관제 · central이 보이는지(망 검사), 운반 중에 끄는 것.
- **스크립트를 직접 치면 이 검사를 건너뜁니다.** 스크립트는 인자 모양과 실물 장치 확인만 합니다. 같은 망 · 같은 주소 비교, 망 검사, 호스트에서 띄운 것과의 겹침 검사가 없으니, 직접 쓸 때는 호스트 실행 창 · tmuxp 세션이 꺼져 있고 다른 PC에 주행 관제 · central이 없는지 직접 확인하세요. 주문 처리(central)가 둘이면 주문판이 둘이 됩니다.
- 같은 이유로 tmuxp 세션(`iponic-local` 등)이나 주행 관제 실행 창(`iponic-fleet`)과 섞어 쓰지 않습니다. 그것들이 도는 동안 운영 화면은 "외부 실행"으로 보고 켜기를 막습니다. 반대로 컨테이너 주행 관제가 돌면 실행 창의 실행 전 검사가 막습니다.

| 호스트 방식 | 컨테이너 방식 |
|---|---|
| 주행 관제 실행 창(`tools/run/fleet_launcher.py`) 또는 tmuxp | `tools/run/fleet_docker.sh <망> up fleet -d …` |
| `ros2 run central central` 또는 tmuxp | `tools/run/fleet_docker.sh <망> up central -d` |
| 실행 창 [정지] · `tools/run/stop_1cha.sh <세션>` | `tools/run/fleet_docker.sh down fleet` · `down central` |

## 준비물

- `docker --version` · `docker compose version`이 나오고 `groups`에 docker가 있어야 합니다(`docker/bridge/README.md` 준비물과 같음). 지원 범위도 같습니다(Linux Docker Engine, Docker Desktop · rootless 아님).
- `local`은 `~/.bashrc`에 개인 도메인 `export IPONIC_MY_DOMAIN=<번호>`(0 ~ 101, 6 아님)가 필요합니다. `real`은 디스커버리 서버 주소 `FLEET_DS=<IP:포트>`가 필요하고, 도메인은 `FLEET_DOMAIN_ID`(없으면 6)입니다. 운영 화면은 화면의 주소 칸 값을 넘깁니다.
- 처음 빌드는 수 분 걸리고, 이미지 크기는 디스크 약 3.8GB입니다(바탕 이미지 `ros:jazzy-ros-base` 받기 포함, 망 속도에 따라 다름). 그 뒤 소스만 바뀌면 소스 층만 다시 빌드합니다. `git pull` 뒤에는 `up`만 치면 됩니다(`up`이 빌드를 먼저 합니다).
- `tools/net/net_ds.sh`의 실물 서버 주소가 바뀌면 이미지에 든 사본이 낡으므로 `up`을 다시 쳐서 빌드합니다.

## 쓰는 법

```
tools/run/fleet_docker.sh <local|real> up fleet [-d] [--fake-robots "<pode1 pode2 pode3 중 일부>|none"] [--fake-arms "<arm_left arm_right arm_ship | arm_left arm_right | arm_ship | none>"] [--confirmed-real-devices] [--rl off|mock|real]
tools/run/fleet_docker.sh <local|real> up central [-d]
tools/run/fleet_docker.sh <local|real> check
tools/run/fleet_docker.sh down <fleet|central>
tools/run/fleet_docker.sh logs <fleet|central> [-f]
```

- 서비스 이름(`fleet` · `central`)은 늘 적습니다. `down`은 그 서비스만 내리고 다른 하나를 건드리지 않습니다.
- `-d`를 빼면 앞에서 돕니다(Ctrl+C로 끔).
- `--fake-robots` · `--fake-arms`는 **목업(가짜)으로 둘 장치**입니다. 목록에서 빠진 장치가 실물입니다. 인자를 안 주면 모두 목업(`pode1 pode2 pode3` · `arm_left arm_right arm_ship`)입니다. 허용 목록 밖의 값은 쓰는 법 오류입니다. `central`에는 이 인자가 없습니다.
- `--rl`은 고래밥(RL) 처리입니다(기본 `off`). `mock`이면 관제 설정의 `stand_enabled`를 켠 복사본(컨테이너 안 `/tmp/fleet_params_rl.yaml`)으로 켜고 가짜 출고 팔이 교환과 세우기를 함께 맡습니다. `real`이면 거기에 더해 가짜 출고 팔의 세우기를 끕니다(`fake_stand_box:=false`). 실물 세우기 노드는 따로 켭니다([고래밥 운영 실행 안내](../../docs/RL_운영_실행_안내.md) 2-1). 출고 자리의 실물 팔이 하나라 `mock` · `real`에서는 출고 팔이 목업(`--fake-arms`에 `arm_ship`)이어야 하고, `real`은 실물 망(`real`)에서만 켭니다.
- `check`는 같은 이미지로 망 검사(`ros2 node list` 등) 출력만 하고 끝납니다.

## local과 real

| 망 | 뜻 |
|---|---|
| `local` | 개인 도메인 + `LOCALHOST`. 내 PC 안에서만 보입니다. 실물 장치와 통신할 수 없으므로 **`local`에서 실물 장치를 고르면 거절**합니다(`--fake-robots` · `--fake-arms`로 모두 목업이어야 함). |
| `real` | 도메인 6 + 디스커버리 서버. 학원 망의 다른 PC · 실물 장치와 보입니다. |

브리지 · central · 주행 관제는 **같은 망 · 같은 주소**로 띄웁니다. 다르면 서로 못 보는 채로 켜져 주문이 흐르지 않습니다(운영 화면은 이것을 막습니다).

## 실물 장치 확인

실물 장치(목업이 아닌 Pode · Phody · Phony)가 하나라도 있으면 켜기 전에 한 번 확인합니다.

- 터미널에서 직접 치면 `[y/N]`으로 묻습니다. 터미널이 아니면 켜지 않습니다.
- `--confirmed-real-devices`를 붙이면 질문을 건너뜁니다. 실물이 있을 때만 의미가 있고, **이 인자는 운영 화면이 확인 창에서 [확인]을 받은 호출에만 붙입니다.** 터미널에서 직접 쓰면 실물 장치가 움직이는 것을 알고 쓰세요. 환경 변수로는 건너뛸 수 없습니다.
- `real` 망에 붙는 것 자체는 묻지 않습니다(망 검사가 다른 주행 관제 · central을 막기 때문).

## 실물 Pode를 쓸 때 (도킹 · 영상)

실물로 고른 Pode마다 컨테이너가 PC 도킹 노드(`/podeN/dock` 액션 서버)와 영상 받기(`camera_rx`, UDP → `/podeN/camera/image_raw`)를 함께 띄웁니다. 둘 중 하나라도 없으면 실제 도킹이 되지 않습니다(영상이 없으면 `CAMERA_LOST`). 목업 Pode에는 둘 다 띄우지 않습니다.

**컨테이너를 켜기 전에 로봇에서 할 일**

| 할 일 | 방법 |
|---|---|
| 로봇의 도킹 서버를 비킴 | 로봇을 `DOCK_STUB=1`로 시작합니다(`tools/real_pode/start.sh`). 로봇의 도킹 서버가 `/<ns>/dock_fsm`으로 비켜, PC 도킹 노드가 `/<ns>/dock`을 맡습니다 |
| 영상 보내기 | 로봇에서 `pode/pode_vision/scripts/camera_tx.sh <이 PC 주소>`. 주소는 이 컨테이너를 띄운 PC이고, 포트는 `config/robots.yaml`의 그 로봇 `udp_port`(pode1 4000 · pode2 4001 · pode3 4002)입니다 |

운영 화면은 켜기 전 망 검사에서 실물로 고른 Pode의 `/podeN/dock`이 이미 보이면 막습니다. 로봇이 `DOCK_STUB=1` 없이 떠 있어 도킹 서버가 둘이 되는 것을 막기 위해서입니다. 스크립트를 직접 칠 때는 이 검사가 없으니 로봇 쪽을 먼저 확인하세요.

**같이 두지 않는 것**: 호스트에서 `ros2 launch pode_vision vision.launch.py`(영상 받기)나 도킹 노드를 따로 띄우지 않습니다. 같은 UDP 포트 · 같은 `/podeN/dock` 서버가 둘이 됩니다. 비상정지 노드도 브리지 컨테이너가 띄우므로 따로 띄우지 않습니다.

**켠 뒤 확인** (같은 도메인 · 디스커버리 설정의 셸)

| 확인 | 명령 | 기대 |
|---|---|---|
| 도킹 노드 | `ros2 action list --no-daemon \| grep dock` | 실물 Pode마다 `/podeN/dock` 하나 |
| 영상 받기 | `ros2 node list --no-daemon \| grep camera_rx` | 실물 Pode마다 하나 |
| 영상 속도 | `ros2 topic hz /pode1/camera/image_raw` | 약 13 fps |
| 실제 도킹 | 주문 한 건을 넣고 `tools/run/fleet_docker.sh logs fleet -f` | `DOCK_OK ... dry_run=False` 다음 `DOCKED at WORK` |

- `DOCK_FAIL ... reason=CAMERA_LOST`: 영상이 안 들어옵니다. 로봇의 `camera_tx.sh`가 이 PC 주소 · 포트로 보내는지 보세요.
- 브리지 · central이 주행 관제를 못 봄: 디스커버리 주소가 서로 다릅니다. 운영 화면의 주소 칸(기본값은 `tools/net/net_ds.sh`의 값)이 지금 망의 서버인지 보세요.

## 붙이는 폴더

컨테이너를 내려도 아래가 호스트에 남습니다.

| 호스트 | 내용 |
|---|---|
| `~/.ros` | ROS 로그(비상정지 상태 파일 `estop_state.json`은 브리지 컨테이너가 같은 폴더에 씁니다) |
| `~/iponic_logs/comm` | 통신 기록(`comm_log`) |

`record:=` 기록 파일은 쓰지 않아 붙이지 않습니다. 컨테이너는 호스트 uid · gid로 돌고, 두 폴더는 `fleet_docker.sh`가 `up` 전에 내 계정으로 만듭니다.

## 켜고 끄는 순서

- 켜기: DB → 브리지 → central → 로봇 전원 → Pode 연결(운영 화면, 모두 준비됨) → 주행 관제 → 관리자 화면 [비상정지] → 정지 확인 → [비상정지 해제] → Pode 상태 · 영상 확인 → [작업 시작](모두 같은 망 · 같은 주소). central은 브리지를 찾을 때까지 기다리므로 먼저 켜도 동작은 하지만 이 순서로 켭니다.
- 끄기: 관리자 화면 [서비스 정지] → 배정된 운반 완료 · 실제 정지 확인 → 주행 관제 → Pode 연결 [정지](성공 확인) → central → 브리지 → DB → 로봇 전원.
- 자세한 순서와 까닭은 `docs/superpowers/specs/2026-12-23-fleet-container-ops-design.md` 8장과 `docs/운영_화면_사용_안내.md` 4-1을 따릅니다.
- 운반 중(`RUN`)에 끄면 주행 관제는 운반 건이 보류(`HELD(FLEET_RESTART)`)로 돌아가고, central은 주문판을 다시 세우는 동안 새 운반 건이 `NOT_READY`로 밀립니다. 운영 화면은 `RUN`이면 끄기를 막습니다.

## 고칠 때

```bash
bash docker/fleet/test_fleet_docker.sh
```

docker 데몬 · ROS 없이 돌고, 마지막 줄이 `통과 N · 실패 0 · …`이어야 합니다. 판단 코드 시험은 `PYTHONPATH=tools/run python -m pytest tools/run/test -q`입니다. CI가 이미지를 빌드하지 않고 이 셸 시험도 CI에 없으므로, 이 폴더나 `fleet_docker.sh`를 바꾼 PR은 PR 전에 위 시험과 `tools/run/fleet_docker.sh local up fleet -d --fake-robots "pode1 pode2 pode3" --fake-arms "arm_left arm_right arm_ship"`로 실제로 뜨는지 봅니다.

## 문제 해결

- 도메인이 달라 안 보임: 켤 때 나오는 알림의 망 · 도메인과 호스트의 `echo $ROS_DOMAIN_ID`를 비교하세요. 설정을 바꿨으면 호스트에서 `ros2 daemon stop`.
- 목록은 보이는데 서비스 호출 · 토픽 데이터가 안 옴: 컨테이너는 `ipc: host`에 내 uid로 돕니다. `/dev/shm/fastrtps_*` 파일 주인이 다른 계정이면 `fastdds shm clean`.
- 비상정지 포트 8100 사용 중: 비상정지는 브리지 컨테이너에서 뜹니다. 브리지가 꺼져 있는데도 쓰는 중이면 호스트의 주행 관제 · 비상정지가 떠 있는 것이니 그 세션을 먼저 끄세요.
- 끄기가 20초를 넘고 `Exited (137)`: 강제로 끈 것입니다. `tools/run/fleet_docker.sh logs fleet`로 무엇이 늦게 끝났는지 보세요.

## 맨 끝

- 이미지를 팀 밖 저장소에 올리지 않습니다(실물 서버 주소가 이미지에 들어 있음).
- 5회차 결정 3을 주행 관제 · central로 넓혔습니다(설계 검토 사항 Q-30, 사용자 12-23). 설계: `docs/superpowers/specs/2026-12-23-fleet-container-ops-design.md`.
