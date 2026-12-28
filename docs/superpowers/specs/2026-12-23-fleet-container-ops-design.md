# 주행 관제 · central 컨테이너와 운영 화면 실행 · 정지 설계

- 버전 v0.8 (2026-12-28, 비상정지 노드는 주행 관제 컨테이너가 아니라 브리지 컨테이너가 띄움. 설계 `2026-12-28-estop-with-bridge-design.md`. 검사 · 상태 읽기 · 붙이기 줄에 "12-28"로 덧붙임. v0.7 2026-12-25 고래밥(RL) 처리 `--rl` · `IPONIC_RL`, 설계 `2026-12-25-ops-rl-and-map-design.md`)
- 브랜치 `feat/sprint8-fleet-docker`. 운영 화면 브랜치 `feat/sprint8-bridge-docker`에서 따서 그 위에 쌓습니다. 운영 화면 PR이 `dev`에 병합되면 `dev`를 합친 뒤 이 브랜치를 별도 PR로 올립니다(사용자 12-23, PR 방식은 13장).
- 바탕 문서
  - LAN 운영 설계 v0.3 `docs/superpowers/specs/2026-12-22-lan-container-operations-design.md`. 이 문서가 그 5장 1-c(fleet 컨테이너)와 2-a(운영 화면에서 주행 관제 켜기 · 끄기)를 앞당기고, 6장 3번(central 관리 범위, U8-10)을 닫습니다.
  - 브리지 컨테이너 설계 v0.4 `docs/superpowers/specs/2026-12-17-bridge-docker-design.md`. 이미지 · 스크립트 · 확인 방식을 그대로 따릅니다.
  - 주행 관제 실행 창 설계 v0.5 `docs/superpowers/specs/2026-12-18-fleet-launcher-design.md`. 실행 전 검사와 인자 만들기를 그대로 씁니다.
  - central 재시작 설계 `docs/superpowers/specs/2026-11-28-central-restart-design.md`. central을 끄고 켜도 되는 근거(주문판 다시 세우기)입니다.

## 1. 하려는 것과 까닭

서비스 브리지처럼 주행 관제(fleet)와 central(주문 처리)도 다른 PC에서 원격으로 켜고 끕니다(사용자 12-23). 지금 주행 관제는 관제 PC 앞의 실행 창(`tools/run/fleet_launcher.py`)으로, central은 관제 PC 터미널의 `ros2 run central central`이나 tmuxp 세션으로만 켭니다. 운영 화면은 이미 `127.0.0.1:50001` + SSH 포트 전달로 다른 PC에서 열리고 브리지 · DB 컨테이너를 켜고 끕니다. 여기에 둘을 같은 방식으로 더합니다. 그러면 DB · 브리지 · central · 주행 관제를 운영 화면 하나로 켜고 끌 수 있습니다.

- 주행 관제와 central은 브리지와 같은 방식의 docker 컨테이너로 띄웁니다. 이미지 안에서 빌드합니다(사용자 12-23, 안 A). 이미지 하나에 둘을 담고 컨테이너는 따로 둡니다(사용자 12-23).
- 주행 관제는 실행 방법을 고르고 [실행] · [정지]합니다. 고르는 것: 망(`local` · `real`), Pode1 · Pode2 · Pode3 각각 실물/목업, Phody 실물/목업, Phony 실물/목업(사용자 12-23).
- central은 망만 고르고 [실행] · [정지]합니다.
- 실물 망 디스커버리 서버 주소를 화면에서 입력합니다(사용자 12-23). 브리지 · central · 주행 관제가 함께 씁니다.

## 2. 목표 · 하지 않는 것 · 실패로 보는 것

**목표**
- 다른 PC에서 SSH 포트 전달로 연 운영 화면으로 central · 주행 관제를 켜고 끔. 주행 관제는 고른 값대로.
- 누가 켜도 같은 코드가 돎(이미지에 코드를 담음). 호스트 `colcon build` 상태에 기대지 않음.
- 주행 관제 실행 전 검사는 실행 창과 같음(이미 떠 있는 주행 관제 · 비상정지, 포트 8100, 망에 겹치는 이름). 12-28: 운영 화면에서는 비상정지 · 포트 8100 검사를 브리지 켜기로 옮기고, 주행 관제는 브리지의 비상정지가 준비됐는지를 봅니다.
- 브리지 · central · 주행 관제가 늘 같은 망 · 같은 디스커버리 주소로 뜸.
- 컨테이너를 내려도 비상정지 상태 · 통신 기록 · ROS 로그가 호스트에 남음(LAN 설계 R-3).

**하지 않는 것**
- RL 운영 선택(`stand_enabled`, 세우기 노드). 관제 설정 · launch 인자 전달이 아직 어느 브랜치에도 없고, 세우기 노드는 torch가 필요합니다. 그것들이 `dev`에 들어온 뒤 선택 칸을 더합니다(사용자 12-23). **v0.7에서 더함**: 관제 설정 · 인자 전달(5-2 · 5-3의 `IPONIC_RL` · `--rl`)만 하고, 세우기 노드는 여전히 컨테이너 밖에서 켭니다.
- 호스트 실행 창 · tmuxp 경로를 없애는 것. 그대로 두고, 운영 화면에서는 "외부 실행"으로 봅니다.
- `pc.launch.py`와 fleet · 비상정지 · central 노드 코드를 고치는 것. `estop_it.launch.py`에는 실물 Pode 도킹 인자(5-2, v0.4)와 `fake_stand_box` 전달(v0.7)만 더합니다.
- 실행 창(호스트)의 실물 Pode 도킹. 실행 창 설계 5.6과 같이 범위 밖으로 두고, 컨테이너만 실물 도킹을 띄웁니다(v0.4).
- 컨테이너 자동 재시작(`restart`). 브리지와 같이 비목표.
- 디스커버리 서버 켜기. 운영 화면은 주소의 서버 PC가 ping에 응답하는지만 봅니다(LAN 설계 R-9, v0.5에서 TCP 확인을 바꿈).

**실패로 보는 것**
- 주행 관제나 central이 둘 뜸(호스트 세션과 컨테이너, 또는 실물 망의 다른 PC와 겹침). central이 둘이면 주문판이 둘이 됩니다.
- `local`로 골랐는데 실물 망에 보임, 또는 실물 장치를 고르지 않았는데 실물이 움직임.
- 브리지 · central · 주행 관제가 서로 다른 망이나 주소에 붙어 서로 못 보는 채로 켜짐.
- 운반 중(`RUN`)에 원격에서 주행 관제나 central이 꺼짐(확인 없이). 주행 관제는 운반 건이 `HELD(FLEET_RESTART)`로 돌아가고(C-01), central은 주문판을 다시 세우는 동안 새 운반 건이 `NOT_READY`로 밀립니다.
- 컨테이너를 내렸더니 비상정지 상태 파일이 사라져 다음 실행이 옛 상태를 모름.

## 3. 바뀌는 결정

| 결정 | 지금 | 바뀜 |
|---|---|---|
| 5회차 결정 3 · Q-30 "fleet은 컨테이너 밖" | 결정(12-17) | 주행 관제 · central도 컨테이너로(사용자 12-23). Q-30에 덧붙임 줄 |
| LAN 설계 5장 1-c · 2-a "담당자 협의 · 동의 뒤" | v0.3 | 사용자가 앞당김(12-23). 박정욱 님(fleet 담당)은 이 PR 리뷰에서 확인. 협의 초안(`참고사항/스프린트_8회차/협의_fleet_실행창_운영화면_…`)에 항목을 더함 |
| LAN 설계 6장 3번 · U8-10 "central은 상태만" | 열림 | 닫음: 운영 화면에서 켜고 끔(사용자 12-23). 재시작 복구 조건은 central 재시작 설계로 이미 있음. central 담당은 사용자라 협의 없음 |
| 실행 창 설계 2장 "다른 PC나 원격에서 켜지 않는다. 웹 화면에 버튼을 두지 않는다(관리자 웹은 인증이 없음)" | v0.5 | 운영 화면은 `127.0.0.1`만 열리고 SSH 로그인을 거치며 Host/Origin을 검사하므로 그 까닭이 풀림. 실행 창 설계에 한 줄 |
| 실행 창 Pode 선택 | 세 대를 하나로 | 대수별(사용자 12-23). 판단 코드를 함께 쓰므로 실행 창도 칸이 셋 |

## 4. 방법 비교

**담는 방식**

| | A. 이미지 안에서 빌드 (고름) | B. 호스트 빌드를 붙임 |
|---|---|---|
| 하는 일 | 브리지 Dockerfile과 같은 꼴로 colcon 빌드 | ROS 바탕 이미지에 `~/iponic_ws`를 같은 경로로 붙여 실행 |
| 좋은 점 | 원격에서 켜는 사람이 관제 PC 빌드 상태를 몰라도 같은 코드. 브리지와 관리 방식이 같음 | 이미지가 작고 코드가 바뀌어도 다시 만들지 않음 |
| 대가 | 코드가 바뀌면 [실행] 때 다시 빌드(브리지 첫 빌드 107초). RL 세우기 노드(torch)를 넣는 날 이미지가 커짐 | 호스트 빌드를 잊으면 옛 코드가 돎. 컨테이너가 프로세스 포장일 뿐 |

사용자가 A를 골랐습니다(12-23). 까닭: 원격에서 켜는 사람에게 "무엇이 돌고 있는지"가 분명해야 함. 호스트 tmux 세션을 운영 화면이 켜는 안(컨테이너 없이)은 사용자가 컨테이너를 원해 뺐습니다.

**central을 두는 곳**

| | 이미지 하나 · 컨테이너 둘 (고름) | 주행 관제 launch에 함께 | central만 따로 이미지 |
|---|---|---|---|
| 내용 | 주행 관제 이미지에 `central`을 더 빌드, compose 서비스 둘 | 한 컨테이너 · 한 launch | 브리지 · 주행 관제와 별도 이미지 |
| 대가 | 없음에 가까움(작은 패키지) | 주행 관제를 다시 켜면 central도 다시 켜짐(주문판 다시 세우기) | 빌드 · 관리할 이미지가 하나 늘어남 |

사용자가 첫 안을 골랐습니다(12-23).

## 5. 구성

```mermaid
flowchart LR
  Ops["운영 화면<br/>127.0.0.1:50001"] -->|fleet_docker.sh| Fleet["주행 관제 컨테이너<br/>iponic-fleet-fleet-1<br/>estop_it.launch.py"]
  Ops -->|fleet_docker.sh| Central["central 컨테이너<br/>iponic-fleet-central-1"]
  Ops -->|bridge_docker.sh| Bridge["브리지 컨테이너"]
  Fleet --> ROS["ROS 망<br/>local: 개인 도메인 · LOCALHOST<br/>real: 도메인 6 · 디스커버리 서버"]
  Central --> ROS
  Bridge --> ROS
  Fleet -->|붙인 폴더| Host["호스트<br/>~/.ros · ~/iponic_logs/comm"]
  Central -->|붙인 폴더| Host
```

### 5-1. 이미지 (`docker/fleet/`)

- `Dockerfile`: 브리지와 같은 바탕(`ros:jazzy-ros-base`), 같은 규칙(경로를 하나씩 복사, `package.xml` 먼저 복사해 의존 층 캐시, symlink 없이 빌드, `IPONIC_GIT_REV`는 빌드 뒤 층).
- 빌드할 패키지: `estop_it.launch.py`가 실제로 끌어오는 것과 `central`. 지금 확인한 목록은 `fleet_interfaces`, `fleet_core`, `fleet_manager`, `estop`, `fake_robots`, `pode_fsm`, `pode_nav_config`, `iponic_bringup`, `central`, 그리고 실물 Pode 도킹에 쓰는 `pode_dock` · `pode_vision`(캘리브레이션 `calib/*.npz` 포함), `pode_vision`이 exec 의존으로 적은 `podeamr`(기본 YOLO 모델, PR #110부터)과 포트 표 `config/robots.yaml`(v0.4). 영상 받기 GStreamer 플러그인(`gstreamer1.0-plugins-good` · `-bad` · `gstreamer1.0-libav`)은 apt로, OpenCV는 apt `python3-opencv`(GStreamer 지원 판)를 rosdep으로 받습니다. 빠진 것이 있으면 이미지 시험(11장)이 launch를 끝까지 못 띄우는 것으로 드러납니다. `pode_nav_config`이 적은 로봇 전용 저장소 안 패키지(`pode_scan_filter` · `pode_tray_filter` 등)는 이미지에 넣지 않고 rosdep `--skip-keys`로 뺍니다. 저장소 안 의존이 빌드 목록에도 skip-keys에도 없으면 셸 시험(`test_fleet_docker.sh`)이 이미지 빌드 전에 잡습니다.
- 가상환경 · 파이썬 의존은 이 패키지들이 실제로 import하는 것만(브리지처럼 시험 의존은 뺌).
- 이미지 이름 `iponic/fleet:dev`, compose 프로젝트 `iponic-fleet`, 서비스 `fleet` · `central`, 컨테이너 `iponic-fleet-fleet-1` · `iponic-fleet-central-1`.

### 5-2. 실행 (`docker/fleet/compose.yaml`, `entrypoint.sh`)

- 두 서비스 모두 브리지와 같음: `network_mode: host`, `ipc: host`, `init: true`, `user: 호스트 uid:gid`, `restart` 없음. `depends_on` 없음(따로 켜고 끔).
- 정지 여유 `stop_grace_period`는 실행 창의 정지와 맞춤(비상정지 노드가 상태 파일을 쓰고 끝날 만큼). 값은 빌더 몫. 12-28: 주행 관제 컨테이너는 이제 비상정지 노드를 띄우지 않음(브리지 컨테이너로 옮김).
- 붙이는 폴더(R-3):
  - `${HOME}/.ros` → 컨테이너 `HOME/.ros`: 비상정지 상태 파일 `~/.ros/estop_state.json`(기본 경로 그대로)과 ROS 로그. 호스트 실행과 같은 파일을 써서, 실행 창으로 켜든 컨테이너로 켜든 비상정지 상태가 이어짐. central도 ROS 로그만 같은 곳에. 12-28: 상태 파일은 브리지 컨테이너가 같은 `~/.ros`에 쓰고, 이 폴더 붙이기는 ROS 로그 때문에 남김.
  - `${HOME}/iponic_logs/comm` → 통신 기록(`comm_log` 기본 `~/iponic_logs/comm`). 두 서비스 모두.
  - `record:=` 기록 파일은 실행 창도 쓰지 않으므로 붙이지 않음. `result_dir`(`/tmp/iponic_result`, 가짜 장치 결과)는 컨테이너 안에 두고 버림.
- `entrypoint.sh`가 망 설정을 `tools/net/net_ds.sh`로 합니다(브리지 entrypoint와 같은 길).
  - `local`: `FLEET_DOMAIN_ID=$IPONIC_MY_DOMAIN FLEET_LOCAL=1`.
  - `real`: 도메인 `FLEET_DOMAIN_ID`(없으면 6), 서버 `FLEET_DS`(운영 화면이 입력한 주소).
  - 그다음 서비스에 따라 `fleet`: `ros2 launch iponic_bringup estop_it.launch.py with_estop:=false fake_robots:=… fake_arms:=… dock_node_robots:=…`(12-28: 비상정지 노드는 띄우지 않음), `central`: `ros2 run central central`.
  - `dock_node_robots`는 실물로 고른 Pode(가짜 목록에 없는 Pode)입니다. `estop_it.launch.py`는 이 로봇마다 PC 도킹 노드(`pc.launch.py`가 `pode_dock`으로 띄움)와 영상 받기(`pode_vision vision.launch.py robot:=podeN`, `with_dock` 꺼짐)를 함께 띄웁니다. 실물 도킹에는 둘이 다 있어야 합니다(영상이 없으면 `CAMERA_LOST`, 도킹 대역 `dock_wait_robots`는 실제로 도킹하지 않고 주차 자리를 거절). 목업 Pode는 둘 다 띄우지 않습니다(v0.4, 사용자 12-23). 12-23 실물 시험 명령(`pc.launch.py` 직접)과 달리 `estop_it.launch.py`를 그대로 씁니다. 실물 시험 명령과 같은 값(`use_sim_clock:=false` · 가짜 central · 브리지 대역 · 감시 노드 끔, 지도 v7은 시나리오 `real_three_orders`가 가리킴)이 이미 고정돼 있고, 비상정지 노드도 함께 띄웁니다. `real`에서 디스커버리 주소가 비면 `fleet_docker.sh`가 시작하지 않습니다(5-3).
  - 로봇 쪽 준비는 컨테이너 밖입니다: 로봇을 `DOCK_STUB=1`로 시작(`tools/real_pode/start.sh`), 로봇에서 `camera_tx.sh <이 PC 주소>`로 영상을 보냄(포트는 `config/robots.yaml`의 `udp_port`). `docker/fleet/README.md`에 적습니다.
- 컨테이너 환경에 망 · 서버 · 고른 값(`fake_robots` · `fake_arms`)을 남겨, 운영 화면이 "지금 도는 값"을 읽게 합니다(칸 이름은 빌더 몫).
- 고래밥(RL) 처리 `IPONIC_RL`(v0.7): `mock` · `real`이면 entrypoint가 이미지 안 `pc/fleet_core/fleet_core/data/fleet_params.yaml`을 `/tmp/fleet_params_rl.yaml`로 복사하며 `stand_enabled: false` 한 줄만 `true`로 바꾸고(그 줄이 하나가 아니면 끝냄) `params_file:=`로 넘깁니다. `real`이면 `fake_stand_box:=false`도 넘깁니다(`estop_it.launch.py`가 `pc.launch.py`로 전달, 기본 `true`). 빈 값은 `off`. RL 운영의 v0.1 비목표("RL 제외")를 이 줄로 좁힙니다.

### 5-3. 스크립트 (`tools/run/fleet_docker.sh`)

`bridge_docker.sh`와 같은 꼴과 시험 방식(셸 시험 `docker/fleet/test_fleet_docker.sh`).

```
fleet_docker.sh <local|real> up fleet [-d] [--fake-robots "<이름들>|none"] [--fake-arms "<이름들>|none"] [--confirmed-real-devices]
fleet_docker.sh <local|real> up central [-d]
fleet_docker.sh down <fleet|central> | logs <fleet|central> [-f]
```

- 서비스 이름(`fleet` · `central`)은 늘 적습니다. 하나를 끌 때 다른 하나를 건드리지 않습니다(`docker compose stop` + `rm`처럼 그 서비스만, 빌더 몫).
- 인자 값은 허용 목록만 받습니다: `--fake-robots`는 `pode1` · `pode2` · `pode3`의 부분집합 또는 `none`, `--fake-arms`는 `arm_left arm_right`(함께) · `arm_ship`의 조합 또는 `none`. 다른 글자는 쓰는 법 오류. `central`에는 이 인자를 받지 않음.
- `--rl off|mock|real`(v0.7, 기본 `off`, `fleet`에서만): `mock` · `real`인데 `--fake-arms`에 `arm_ship`이 없으면(출고 팔 실물) 거절하고, `local`에서 `real`도 거절합니다. 값은 `IPONIC_RL`로 컨테이너에 넘깁니다.
- `local`인데 실물 장치가 하나라도 있으면(목업 목록에서 빠진 장치) 거절합니다. `LOCALHOST`라 실물 장치와 통신할 수 없기 때문입니다.
- 실물 장치가 있으면 터미널에서는 `[y/N]`으로 묻고, 터미널이 아니면 `--confirmed-real-devices`가 있을 때만 켭니다. 브리지 `--confirmed-real`과 같은 규칙이고, 환경 변수로는 건너뛸 수 없습니다. 이 인자를 붙이는 호출자는 운영 화면 하나입니다.
- `real` 망 연결 자체는 묻지 않습니다. 실행 창과 같이 망 검사가 "이미 다른 주행 관제 · central이 보임"을 막기 때문입니다(6장).
- 스크립트는 실행 전 검사(6장)를 하지 않습니다. 검사는 파이썬 판단 코드에 두고 운영 화면이 부릅니다. 스크립트를 손으로 쓰면 검사를 건너뛴다는 것을 README에 적습니다(`bridge_docker.sh local`과 같은 수준).

### 5-4. 판단 코드 (`tools/run/fleet_launcher_core.py`, 실행 창과 함께 씀)

- `Choice`의 `pode_mock` 하나를 `pode1_mock` · `pode2_mock` · `pode3_mock` 셋으로 나눕니다. `launch_args`는 목업으로 고른 Pode 이름만 `fake_robots`에 넣습니다(모두 실물이면 `none`). `pc.launch.py`가 섞기를 이미 받습니다(`fake_robots:="pode2 pode3"`).
- `network_verdict`의 목업 이름 겹침 검사도 대수별로 봅니다.
- 저장 파일 `~/.config/iponic/fleet_launcher.json`: 칸 `pode1` · `pode2` · `pode3`을 새로 두고, 옛 칸 `pode`만 있으면 세 대에 똑같이 적용해 읽습니다. 쓸 때는 새 칸만 씁니다.
- 실행 창 창(tkinter)도 Pode 칸을 셋으로 바꿉니다. 그 밖의 실행 창 동작은 그대로입니다.
- `Choice`에 망(`local` · `real`)은 넣지 않습니다. 실행 창은 `real`만 쓰고, 망은 운영 화면의 조작 값입니다.

## 6. 운영 화면 (`tools/ops/`)

### 6-1. 조작

허용 목록에 넷을 더합니다.

| 조작 | 본문 | 실행 |
|---|---|---|
| 주행 관제 켜기 | `{"target":"fleet","verb":"start","net":"local"\|"real","server":"IP:포트","devices":{"pode1":"mock"\|"real","pode2":…,"pode3":…,"phody":…,"phony":…},"confirmed":bool}` | `fleet_docker.sh <net> up fleet -d --fake-robots … --fake-arms …` (+ 실물이 있고 확인됐으면 `--confirmed-real-devices`) |
| 주행 관제 끄기 | `{"target":"fleet","verb":"stop","confirmed":bool}` | `fleet_docker.sh down fleet` |
| central 켜기 | `{"target":"central","verb":"start","net":…,"server":…}` | `fleet_docker.sh <net> up central -d` |
| central 끄기 | `{"target":"central","verb":"stop","confirmed":bool}` | `fleet_docker.sh down central` |

- `devices`는 다섯 칸이 모두 있어야 하고 값은 `mock` · `real`만. 모르는 칸이면 400.
- `server`는 `real`일 때만 받고 `fleet_launcher_core.check_server`로 검사합니다(`IP:포트` 하나). `local`이면 받지 않습니다.
- 브리지 켜기도 `real`이면 `server`를 받습니다(6-2).

### 6-2. 디스커버리 주소 (브리지 · central · 주행 관제 공용)

- 화면의 "디스커버리 서버" 칸에 입력란 하나. 셋이 다른 서버에 붙으면 서로 못 보므로(LAN 설계 R-6) 칸을 나누지 않습니다.
- 처음 값은 실행 창 저장 파일의 `server`(없으면 `net_ds.sh`의 `DS_FLEET`). 주행 관제를 켜면 고른 값과 주소를 실행 창 저장 파일에 저장합니다(`save_settings`). 실행 창과 운영 화면이 같은 "마지막 값"을 봅니다.
- 브리지 `real` 켜기는 이 주소를 `bridge_docker.sh`에 `FLEET_DS`로 넘깁니다(지금은 운영 화면을 띄운 셸 값 그대로). 스크립트는 이미 이 값을 받습니다. 운영 화면을 띄운 셸의 다른 환경 값은 지금처럼 그대로 넘깁니다.
- `real` 브리지 확인 질문(`REAL_WARNING`)의 서버 자리에 입력한 주소가 들어갑니다.
- 디스커버리 서버 칸의 응답 확인(서버 PC ping, v0.5)은 켜진 실물 망 컨테이너의 주소, 없으면 저장된 값 · 기본값으로 합니다. 입력 칸에 새로 넣은 주소는 켜기를 누를 때 확인합니다(v0.5에서 지금 코드에 맞춤).
- 이미 켜진 컨테이너 가운데 `real`인 것이 있으면 입력란에 그 주소를 보이고 잠급니다(다른 주소로 셋째를 켜는 일을 화면에서부터 막음). 아래 막는 조건이 한 번 더 막습니다.

### 6-3. 같은 망 · 같은 주소 (막는 조건, 셋 공통)

브리지 · central · 주행 관제 가운데 하나를 켤 때, 이미 켜진 다른 컨테이너와 망이 다르거나(`local`과 `real`), 둘 다 `real`인데 주소가 다르면 막습니다(사용자 12-23 검토 반영, 제 판단: 알림이 아니라 막음). 까닭: 서로 못 보는 채로 켜지면 주문이 흐르지 않고, 이상 원인을 찾기 어렵습니다. 운영 화면은 컨테이너 환경(브리지는 `IPONIC_NET` · `IPONIC_FLEET_DS`, 새 둘은 5-2의 칸)을 읽어 비교합니다. 호스트에서 띄운 것(외부 실행)은 망을 알 수 없어 비교하지 않습니다.

### 6-4. 막는 조건과 확인 질문

까닭은 모두 보이고, 있으면 실행하지 않습니다. 확인 질문은 까닭이 없을 때만 냅니다.

**주행 관제 켜기**
- 주행 관제 컨테이너가 이미 켜져 있음.
- 호스트에서 띄운 주행 관제가 돎(실행 창 세션 `iponic-fleet`, tmuxp 세션, tmux 밖 프로세스). "그 세션을 먼저 끄세요". 12-28: 호스트 비상정지 · 비상정지 포트 검사는 브리지 켜기로 옮김.
- 12-28: 브리지의 비상정지가 `준비됨`이 아님.
- `local`인데 실물 장치를 고름. `local`인데 운영 화면을 띄운 셸에 `IPONIC_MY_DOMAIN`이 없음.
- `real`인데 주소가 없거나 모양이 틀림, 또는 그 주소의 서버 PC가 ping에 응답하지 않음(서버 프로그램이 도는지는 확인하지 못함. 사용 안내 5-1의 손 확인).
- `real`인데 망 검사(실행 창 `prechecks`의 망 부분): 다른 주행 관제(`/fleet_manager`)가 보임(12-28: `/estop`이 보이는 것은 정상, 브리지 켜기의 망 검사가 `/estop`을 막음), 목업으로 고른 장치 이름이 이미 보임.
- `real`인데 망 검사에서 실물로 고른 Pode의 도킹(`/podeN/dock` 액션 서버)이 이미 보임: 로봇이 PC 도킹 모드(`DOCK_STUB=1`)로 시작되지 않아, 켜면 도킹 서버가 둘이 되고 둘 다 로봇에 움직임 명령을 낼 수 있음. "Pode1의 도킹이 이미 망에 보입니다. 로봇이 PC 도킹 모드로 시작되지 않았습니다. 로봇을 PC 도킹 모드(DOCK_STUB=1)로 다시 시작한 뒤 켜세요". PC 도킹 모드 로봇은 도킹 서버가 `/podeN/dock_fsm`으로 비켜 있어 걸리지 않음. 실행 창의 망 검사에는 넣지 않음(실행 창은 로봇 쪽 도킹을 씀)(v0.4, 사용자 12-23).
- 6-3 같은 망 · 같은 주소.
- 상태를 확인하지 못함(docker · tmux · /proc 실패).
- 확인 질문: 실물 장치를 하나라도 고르면 "실물 장치를 움직입니다: Pode1, 출고 팔(Phony). 계속할까요?" [확인]이면 `confirmed: true`로 다시 보내고 `--confirmed-real-devices`를 붙임.
- 알림(막지 않음): central이 "실행 중"이 아니면 "주문 처리(central)가 실행 중이 아니라 주문이 흐르지 않습니다" 한 줄.
- Pode 연결(v0.6, 사용자 12-24, Pode 연결 설계 `2026-12-24-pode-connect-design.md` 5-2).
  - 아래 막음과 동의는 **지금 세션에 있고 실물로 고른 Pode**에만 적용.
  - 그 가운데 준비된 것이 0대면 막음: "준비된 Pode가 없습니다. Pode 연결이 끝난 뒤 켜세요".
  - 낡은 세션(연결 스크립트가 돌지 않고 멈춤 · 확인 중 · 진행 중 · 준비됨, 또는 60초 넘게 단계 없음. 정지 중 · 정지됨 제외)은 그것만으로 막지 않음. 1대 이상 준비됐으면 모두 준비됨이어도 아래 경고창을 내고, 글에 "Pode 연결이 멈춰 표시된 준비 상태는 마지막으로 확인한 것이며, 더는 지켜보지 않습니다. 실패한 Pode는 [다시 시작]하거나 주행 관제에서 목업으로 고르세요."를 넣음.
  - 1대 이상 준비됐고 준비 안 된 Pode가 남으면 경고창(Pode별 상태, "도킹 실패가 발생할 수 있습니다.", 실물 장치 목록)을 내고, 문구 `준비 안 된 Pode 확인`을 손으로 입력해야 켬. 이 동의가 실물 장치 확인 질문을 대신함. 동의해도 진행 중인 연결은 취소되지 않고(다음 Pode 시작 직전에만 주행 관제를 확인), 준비 안 된 Pode는 비상정지를 따르지 않을 수 있음.
- Pode 알림(막지 않음, v0.6): 실물로 고른 Pode가 지금 세션에 없으면(세션이 아예 없어도) "PodeN은 이 화면에서 연결하지 않았습니다. 따로 띄웠다면 무시하세요". 요청이 받아들여진 뒤에 보임. 따로 띄운 실물 Pode를 목업으로 바꾸려면 먼저 망에서 내려야 함(겹침 검사에 보임).

**central 켜기**
- central 컨테이너가 이미 켜져 있음.
- 호스트에서 띄운 central이 돎(tmux 세션 이름 또는 `프로세스 <pid>`, `ros2 run central central`의 프로세스로 찾음).
- `local`인데 `IPONIC_MY_DOMAIN`이 없음. `real`인데 주소가 없거나 틀리거나 응답하지 않음.
- `real`인데 망 검사: 다른 central이 보임(노드 `/central` 또는 `/central/state` 토픽을 내는 노드, 정확한 이름은 빌더가 central 코드에서 확인). 주문판이 둘이 되기 때문입니다.
- 6-3 같은 망 · 같은 주소. 상태를 확인하지 못함.

**주행 관제 끄기 · central 끄기** (같은 규칙)
- 호스트에서 띄운 것은 끄지 않음(브리지와 같음).
- 브리지가 응답하고 서비스가 실행 중(`run_mode` `RUN`)이면 막음: "서비스가 실행 중입니다(RUN). 관리자 화면에서 [서비스 정지]를 먼저 누르세요". 까닭은 2장 실패 목록.
- 브리지가 응답하지 않으면 확인 질문: "브리지가 응답하지 않아 운반 중인지 모릅니다. 그래도 끌까요?" 운반 중이었다면 2장의 되돌림을 감수하고 끕니다(사용자 12-23 확정: 브리지가 죽었을 때도 원격으로 정리할 수 있게).
- 브리지가 응답하는데 `run_mode`가 `RUN`이 아니면(`PAUSE` 또는 값 없음) 막지 않습니다. 브리지 끄기 규칙과 같습니다.

망 검사(주행 관제 · central `real`)는 호스트 빌드에 기대지 않도록 이 이미지로 잠깐 돌립니다(`docker run --rm --network host --ipc host … ros2 node list` 등). 이미지가 아직 없으면 빌드부터 하고 검사합니다(빌더 몫: 빌드와 검사의 순서를 한 조작 안에 둠).

### 6-5. 상태 읽기

- 컨테이너 기준(브리지와 같음): `docker inspect`로 켜짐 여부, 망, 주소, 고른 값.
- 주행 관제: 컨테이너 init PID(`docker inspect .State.Pid`)의 자손에 `fleet_manager_node`가 있는지(12-28: `estop_node`는 브리지 컨테이너에서 확인)로 `Observation`을 만들어 `status_from`(켜는 중 30초 · 켜짐 · 이상)을 그대로 씁니다. 나이는 컨테이너 시작 시각.
- central: 컨테이너 켜짐 여부와, 브리지가 알려 주는 `work_state.central` 단계(연결 중 · 주문판 갱신 중 · 실행 중 · 연결 안 됨)를 함께 보입니다. 브리지가 꺼져 있으면 단계는 "알 수 없음".
- 컨테이너 밖에서 도는 주행 관제 · 비상정지 · central은 "외부 실행"(tmux 세션 이름 또는 `프로세스 <pid>`). 컨테이너 안 프로세스도 호스트 /proc에 보이므로, 그 컨테이너의 자손이 아닌 것만 외부로 셉니다(운영 화면 브리지 판단과 같은 원칙).
- 로그: `docker logs --tail 200 <컨테이너>`(표준 오류 합침).

### 6-6. 화면

```
┌ 주문 처리(central) ──────── 꺼짐 ┐   ┌ 주행 관제 ───────────────────────── 꺼짐 ┐
│ 단계: 알 수 없음                  │   │ 망 [실물 망(real)▾]                        │
│ 망 [실물 망(real)▾]               │   │ Pode1 [목업▾] Pode2 [목업▾] Pode3 [목업▾]   │
│ [실행] [정지]             [로그]  │   │ 작업셀 팔(Phody) [목업▾] 출고 팔(Phony) [목업▾] │
└───────────────────────────────────┘   │ [실행] [정지]                      [로그] │
                                        │ 실행 중: 실물 망 · Pode1 실물 · 나머지 목업 │
                                        └────────────────────────────────────────────┘
디스커버리 서버  서버 PC 응답함   주소 [192.168.0.252:11811]  (브리지 · central · 주행 관제 공용)
```

- 켜져 있는 동안 선택 칸은 지금 도는 값으로 보이고 잠김. 꺼져 있으면 마지막으로 고른 값이 처음 값.
- 망 고르기는 칸마다 두되, 6-3 때문에 이미 켜진 것이 있으면 그 망이 처음 값.
- 12-28: "주행 관제가 꺼져 있는 동안 비상정지 장치도 꺼져…" 줄은 브리지 칸의 "브리지가 꺼져 있는 동안 비상정지 장치도 꺼져 있어 주행 관제를 켤 수 없습니다."로 옮김.

### 6-7. 조작 이력

주행 관제 · central 조작도 한 줄. `net`, 주소, 주행 관제는 고른 장치(`devices`)를 남깁니다(비밀 아님).

## 7. 실행 전 검사 정리

실행 창 `prechecks`(로컬 → 망 → 로컬 한 번 더)를 운영 화면에서 그대로 따릅니다. 다른 점만:

| 항목 | 실행 창 | 운영 화면(컨테이너) |
|---|---|---|
| 로컬: 이미 떠 있음 | 세션 `iponic-fleet` 있음 | 컨테이너 켜짐, 또는 호스트 주행 관제(12-28: 호스트 비상정지는 브리지 켜기에서 봄) |
| 망 검사 | 호스트 빌드로 `ros2 node list` · `service list` | 주행 관제 이미지로 같은 명령 |
| 망 | `real`만 | `local`이면 망 검사 없음(`LOCALHOST`, 내 PC 안). 로컬 검사만 |

## 8. 운영 순서 (LAN 설계 4장에 더함)

- 켜는 순서(v0.6): DB → 브리지 → central → 로봇 전원 → **Pode 전부 연결(준비됨, 로봇 상태 `ESTOP`)** → 작업 공간 비우기 · 서비스 정지 확인 → 주행 관제 → 관리자 화면 [비상정지] → 정지 표시와 장치의 실제 정지 확인(확인하지 못하면 해제 · 작업 시작을 하지 않음) → [비상정지 해제] → Pode 상태(`IDLE`) · 영상 확인 → [작업 시작]. 컨테이너는 모두 같은 망 · 같은 주소(6-3). 비상정지 노드는 저장된 마지막 값을 다시 내므로 켠 직후 해제 상태일 수 있습니다. 주행 관제를 다시 켤 때도 같은 순서. central은 브리지를 찾을 때까지 "연결 중"으로 기다리므로 브리지보다 먼저 켜도 동작은 하지만, 화면 안내는 이 순서로.
- 끄는 순서: 관리자 화면 [서비스 정지] → 배정된 운반 완료 · 실제 정지 확인 → 주행 관제 정지 → Pode 세션 정지 성공 확인 → 로봇 전원 끄기 → central 끄기 → 브리지 끄기 → DB 끄기.

## 9. tmuxp · 실행 창과 함께 쓸 때

- tmuxp 세션(`iponic-local` 등)은 브리지 · central · 주행 관제를 한 세션에 띄웁니다. 이 세션이 도는 동안 운영 화면은 셋 모두 "외부 실행"으로 보고 켜기를 막습니다. 섞어 쓰지 않습니다.
- 실행 창으로 띄운 주행 관제(`iponic-fleet` 세션)는 외부 실행. 반대로 컨테이너 주행 관제가 돌면 실행 창의 실행 전 검사가 그 프로세스를 "이미 돌고 있음(프로세스 <pid>)"으로 막습니다(지금 코드 그대로).

## 10. 바뀌는 문서

- Q-30(`docs/설계/설계_검토_사항.md`): 주행 관제 · central 컨테이너로 결정 바뀜(사용자 12-23) 덧붙임 줄. "박정욱 님 협의 뒤"였던 순서를 "협의 대신 PR 리뷰로 확인"으로 바꿈(사용자 12-23)도 함께 적음.
- LAN 설계 v0.4: 1-c · 2-a를 이 문서로 앞당김, 6장 2번(fleet 컨테이너) · 3번(U8-10) 닫음, 3-1 · 2장 표의 "운영 화면은 켜고 끄지 않음" 고침, 3-2 "이 밖의 일치 검사는 하지 않습니다"를 "컨테이너로 띄운 것끼리는 망 · 주소를 비교해 막음(6-3), 호스트 실행은 비교하지 않음"으로, R-3 줄의 "fleet 기록 파일"은 `record:=`를 쓰지 않아 붙이지 않음으로.
- 실행 창 설계 v0.6: 2장 원격 줄의 까닭, Pode 대수별, 저장 파일 칸.
- 로드맵(`reports/스프린트_8회차/`, 커밋하지 않는 사본): U8-10 닫음, U8-12 바뀜. 사용자가 커밋 여부를 정함.
- `docker/fleet/README.md`(새), `tools/ops/README.md`, `CLAUDE.md` · `AGENTS.md` 안내판 한 줄.
- 협의 초안(커밋하지 않는 폴더): 박정욱 님께 주행 관제 컨테이너 · 원격 켜기 · Pode 대수별 항목. 보내는 시점은 사용자.
- CI: pytest 작업은 기존 단계가 그대로 잡음. 셸 시험을 CI에 더할지는 브리지 셸 시험이 CI에 있는지에 맞춤(빌더가 확인).

## 11. 시험

- 셸 시험 `docker/fleet/test_fleet_docker.sh`: 인자 해석(서비스 이름, 허용 목록, `local` + 실물 거절, `--confirmed-real-devices`는 실물이 있을 때만 의미, `central`에 장치 인자 거절, 바깥 환경 변수로 확인 못 건너뜀), compose 호출 모양(한 서비스만 내림). 브리지 셸 시험과 같은 도우미.
- pytest(ROS 없이)
  - `tools/run/test`: Pode 대수별 `launch_args` 조합(2^3 × 팔), 옛 저장 파일 읽기, 대수별 망 겹침.
  - `tools/ops/test`: 조작 해석(`devices` · `server` · `central`), 막는 조건 · 확인 질문(6-3 같은 망 · 같은 주소 포함), 컨테이너 상태 읽기(가짜 inspect · 가짜 /proc), 명령 모양(`--confirmed-real-devices`는 확인됐고 실물이 있을 때만), 브리지 `real`에 `FLEET_DS`로 입력 주소, 이력에 `devices`.
- 이미지 손 확인(사용자와): 운영 화면에서 DB → 브리지 `local` → central `local` → 주행 관제 `local`(모두 목업) → 주문 한 건 출고 완료 → [서비스 정지] → 주행 관제 · central · 브리지 끄기 → `~/.ros/estop_state.json` 남음. `real`은 학원 망에서 박정욱 님 일정에 맞춰 한 번(실물 Pode 하나).

## 12. 빌더에게 남긴 것

- `stop_grace_period` 값, 한 서비스만 내리는 compose 명령 모양, 컨테이너 환경에 값을 남기는 칸 이름.
- 첫 실행 때 이미지 빌드와 망 검사를 한 조작 안에서 잇는 방법.
- 빌드할 패키지 목록의 마지막 확인(5-1), 망에서 central을 알아보는 이름(6-4).
- 알림 · 막음 문구의 세부(이 문서의 글을 바탕으로).

## 13. PR 방식

- 이 브랜치는 운영 화면 브랜치 위에 쌓습니다. 운영 화면 PR(`feat/sprint8-bridge-docker` → `dev`)은 지금 상태 그대로 먼저 올리고, 병합되면 `dev`를 이 브랜치에 합친 뒤 별도 PR을 올립니다(사용자 12-23, 병합 방식 merge commit). 운영 화면 PR 리뷰 중 운영 화면 쪽이 바뀌면 그 브랜치를 이 브랜치에 다시 합칩니다.
- 브리지 `real`에 입력 주소를 넘기는 변경도 이 PR에 둡니다(운영 화면 PR은 손대지 않음).
- 박정욱 님 리뷰를 받습니다(fleet 실행 방식이 바뀜). PR 본문에 3장 표를 옮깁니다.

## 변경 이력

| 버전 | 날짜 | 내용 |
|---|---|---|
| v0.8 | 2026-12-28 | 비상정지 노드를 브리지 컨테이너로(사용자 12-28, TT-185): 주행 관제는 `with_estop:=false`, 비상정지 · 포트 검사는 브리지 켜기로 |
| v0.6 | 2026-12-24 | 사용자 승인. Pode 연결 준비(사용자 12-24): 6-4 주행 관제 켜기에 지금 세션의 실물 Pode 막음 · 문구 동의와 세션 밖 Pode 알림, 8장 켜는 순서(비상정지 먼저 → 확인 → 해제) · 끄는 순서에 Pode 연결 · 정지 |
| v0.7 | 2026-12-25 | 고래밥(RL) 처리(사용자 12-25): `fleet_docker.sh --rl`, 환경 `IPONIC_RL`, entrypoint의 RL 설정 파일 · `fake_stand_box`, `estop_it.launch.py`에 `fake_stand_box` 인자. RL이면 출고 팔 목업만 |
| v0.5 | 2026-12-23 | 디스커버리 서버 확인을 TCP 접속에서 서버 PC ping으로 바꿈(LAN 설계 R-9 v0.5, 사용자 12-23): 서버가 UDP로만 들어 실제 서버도 응답 없음으로 보이던 것. 6-2 칸 상태가 확인하는 주소를 코드에 맞춤 |
| v0.4 | 2026-12-23 | 실물 도킹(사용자 12-23, 12-23 실물 시험 확인 안내의 "상황 \| 제안" 표대로): 실물 Pode마다 PC 도킹 노드 · 영상 받기를 컨테이너에서 띄움. `estop_it.launch.py`에 `dock_node_robots` 인자, 이미지에 `pode_dock` · `pode_vision` · `config/robots.yaml` · GStreamer. 실물 Pode의 도킹이 이미 망에 보이면 켜기를 막음(6-4, 검토 I-1, 사용자 12-23). 디스커버리 기본값(`net_ds.sh`)은 그대로(사용자 12-23). 실행 창은 그대로 |
| v0.3 | 2026-12-23 | 커밋 전 검토 반영(사용자 12-23): Q-30 덧붙임에 "협의 대신 PR 리뷰"를 적음, 브리지 응답 없을 때 확인 질문 뒤 끄기를 확정, `RUN`이 아니면 끄기 허용 한 줄, LAN v0.4에서 고칠 곳(6장 2번 · 3-2 · R-3) 더함. |
| v0.2 | 2026-12-23 | central 추가(사용자 12-23): 같은 이미지 · 따로 컨테이너, 운영 화면 실행 · 정지, 끄기는 `PAUSE`일 때, 실물 망에 다른 central이 보이면 막음. U8-10 닫음. 검토 반영: 같은 망 · 같은 주소가 아니면 막음(6-3), 켜진 `real`이 있으면 주소 칸 잠금, PR 방식(13장), tmuxp 함께 쓸 때(9장) |
| v0.1 | 2026-12-23 | 처음 작성. 사용자 결정: 컨테이너 안 A(이미지 안 빌드), 운영 화면 실행 · 정지, `local` · `real` 둘 다, Pode 대수별 선택, 실물 망 주소 입력, RL 제외, 별도 PR |
