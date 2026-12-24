# 주행 관제 · central 컨테이너와 운영 화면 실행 · 정지 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 주행 관제와 central을 브리지처럼 docker 컨테이너로 띄우고, 운영 화면(`127.0.0.1:50001`)에서 망 · 장치(Pode1 ~ 3 · Phody · Phony 실물/목업) · 실물 망 디스커버리 주소를 골라 다른 PC에서도 켜고 끕니다.

**Architecture:** 이미지 `iponic/fleet:dev` 하나에 주행 관제 패키지와 `central`을 빌드하고, compose 프로젝트 `iponic-fleet`의 서비스 `fleet` · `central`로 따로 띄웁니다. 켜고 끄는 길은 `tools/run/fleet_docker.sh` 하나(`bridge_docker.sh`와 같은 꼴)이고, 운영 화면은 판단(`ops_core`) → 상태 · 명령(`ops_sys`) → HTTP · 화면(`ops_web`, `static/`) 순서로 넓힙니다. 장치 선택은 실행 창과 같은 판단 코드(`fleet_launcher_core`)를 대수별로 바꿔 함께 씁니다.

**Tech Stack:** Python 3.12, FastAPI 0.165.0 · uvicorn 0.54.0(새 의존 없음), pytest, bash, Docker Engine(rootful) · compose v2, ROS 2 Jazzy(`ros:jazzy-ros-base`), tmux.

**Spec:** `docs/superpowers/specs/2026-12-23-fleet-container-ops-design.md` v0.3

## Global Constraints

- 운영 화면 바인딩 · Host/Origin 검사 · 조작 잠금 하나 · 이력 파일은 지금 그대로(운영 화면 계획 `2026-12-22-ops-screen.md` Global Constraints).
- 컨테이너는 브리지와 같음: `network_mode: host`, `ipc: host`, `init: true`, `user: 호스트 uid:gid`, `restart` 없음(설계 5-2).
- 이미지 이름 `iponic/fleet:dev`, compose 프로젝트 `iponic-fleet`, 서비스 `fleet` · `central`, 컨테이너 `iponic-fleet-fleet-1` · `iponic-fleet-central-1`(설계 5-1).
- 붙이는 폴더: `${HOME}/.ros` → 컨테이너 `HOME/.ros`, `${HOME}/iponic_logs/comm` → 컨테이너 통신 기록 폴더. 다른 폴더는 붙이지 않음(설계 5-2).
- launch 인자는 `fake_robots` · `fake_arms` 둘뿐. launch 파일과 fleet · 비상정지 · central 노드 코드는 고치지 않음(설계 2장).
- 실물 장치를 원격에서 켜는 확인은 명령 인자 `--confirmed-real-devices`로만. 환경 변수로 건너뛸 수 없음(설계 5-3).
- `local`이면 실물 장치를 고를 수 없음(설계 5-3, 6-4).
- 브리지 · central · 주행 관제는 같은 망 · 같은 주소일 때만 켬(설계 6-3).
- 주행 관제 · central 끄기는 `run_mode`가 `RUN`이면 막음, 브리지 응답 없으면 확인 질문(설계 6-4).
- RL 운영 선택(`stand_enabled`)은 넣지 않음(설계 2장).
- 화면 글은 화면에 보이는 말로: "주행 관제", "주문 처리(central)", "비상정지". 코드 값은 괄호 안에만.
- ROS · rclpy를 pytest 대상 모듈에서 import하지 않음(CI pytest는 ROS 없이 돎).
- 빌드 확인은 `cd ~/iponic_ws && colcon build`(symlink 없이). push · PR은 사용자가 요청할 때만.
- 이 PC에서 `bridge_docker.sh local tool setup_db`를 치지 않음(운영 DB를 지움).

공통 시험 명령:
- pytest: `PYTHONPATH=tools/run python -m pytest tools/run/test -q` 와 `PYTHONPATH=tools/ops:tools/run python -m pytest tools/ops/test -q` (`~/venv/iponic/bin/python`, ROS 없는 셸에서도)
- 셸: `bash docker/fleet/test_fleet_docker.sh`, `bash docker/bridge/test_bridge_docker.sh`(브리지 쪽을 건드리지 않았는지)

## Review Focus

1. **옛 실행 창 저장 파일**: `"pode": "real"`만 있는 파일을 읽으면 세 대 모두 실물이어야 함(조용히 목업으로 바뀌면 실물 날 시험이 깨짐) → Task 1 `test_load_settings_old_pode_key_applies_to_all`.
2. **이미 실행 창으로 띄운 주행 관제**: 세션 `iponic-fleet`이 돌 때 운영 화면 [실행]은 "외부 실행"으로 막혀야 함(컨테이너로 두 번째 주행 관제가 뜨면 안 됨) → Task 5 `test_host_launcher_fleet_is_external`, Task 4 `test_fleet_start_blocked_by_external`.
3. **켜진 브리지와 다른 주소로 주행 관제 켜기**: 막혀야 함 → Task 4 `test_fleet_start_blocked_by_other_server`.
4. **실물 망에 다른 PC의 central이 이미 있음**: central 켜기가 막혀야 함 → Task 5 `test_network_blockers_central_seen`.
5. **장치 인자에 허용 밖 글자**(셸 주입 시도 포함): 스크립트가 쓰는 법 오류로 끝나야 함 → Task 3 `t_fake_robots_rejects_injection`.

---

## 파일 구조

| 파일 | 책임 |
|---|---|
| `tools/run/fleet_launcher_core.py` (고침) | `Choice` Pode 대수별, `launch_args`, 망 겹침 대수별, 저장 파일 옛 칸 읽기 |
| `tools/run/fleet_launcher.py` (고침) | 실행 창 Pode 줄 셋 |
| `docker/fleet/Dockerfile` · `compose.yaml` · `entrypoint.sh` · `README.md` (새) | 이미지 · 두 서비스 · 망 설정 · 실행 모드(`fleet` · `central` · `check`) |
| `tools/run/fleet_docker.sh` (새) | 켜기 · 끄기 · 로그 · 망 검사. 인자 검사 · 실물 장치 확인 |
| `docker/fleet/test_fleet_docker.sh` (새) | 셸 시험 |
| `tools/ops/ops_core.py` (고침) | 새 조작 · 상태 자료형 · 막는 조건 · 같은 망 규칙 |
| `tools/ops/ops_sys.py` (고침) | 컨테이너 상태 읽기, 망 검사, 명령 |
| `tools/ops/ops_web.py` · `static/*` (고침) | 망 검사를 판단에 넣음, 화면 |
| 문서 | Q-30, LAN 설계 v0.4, 실행 창 설계 v0.6, README들, 안내판 |

---

### Task 1: Pode 대수별 선택 (`fleet_launcher_core` · 실행 창)

**Files:**
- Modify: `tools/run/fleet_launcher_core.py` (`Choice`, `launch_args`, `MOCK_ACTIONS`, `DEVICE_LABELS`, `_mocks`, `load_settings`, `save_settings`, `choice_notes`)
- Modify: `tools/run/fleet_launcher.py` (`DEVICES`, `self.kind`, 선택 → `Choice`)
- Test: `tools/run/test/test_fleet_launcher_core.py`, `tools/run/test/test_fleet_launcher_window.py`(이미 있는 창 시험이 `pode_mock`을 쓰면 고침)

**Interfaces:**
- Produces:

```python
PODES = ("pode1", "pode2", "pode3")
DEVICE_KEYS = ("pode1", "pode2", "pode3", "phody", "phony")
@dataclass(frozen=True)
class Choice:
    pode1_mock: bool = True; pode2_mock: bool = True; pode3_mock: bool = True
    phody_mock: bool = True; phony_mock: bool = True; server: str = ""
    def mocks(self) -> dict[str, bool]           # 키 DEVICE_KEYS 순서
    def real_devices(self) -> list[str]          # 실물로 고른 키, DEVICE_KEYS 순서
def launch_args(c: Choice) -> dict[str, str]     # {"fake_robots": "pode1 pode3" | "none", "fake_arms": … | "none"}
MOCK_ACTIONS: dict[str, tuple[str, ...]]         # 키 DEVICE_KEYS. podeN → (/podeN/move_to, /podeN/dock, /podeN/retreat)
DEVICE_LABELS = {"pode1": "Pode1", "pode2": "Pode2", "pode3": "Pode3", "phody": "Phody", "phony": "Phony"}
```

- [x] **Step 1: 실패하는 시험**

```python
def test_launch_args_mixed_podes():
    assert launch_args(Choice(pode1_mock=False, pode2_mock=True, pode3_mock=True))["fake_robots"] == "pode2 pode3"
def test_launch_args_all_real_podes(): fake_robots == "none"
def test_launch_args_all_combinations(): 2**3 × (phody, phony) 32가지 모두 fake_robots 이름이 PODES 순서, fake_arms는 지금 규칙 그대로
def test_load_settings_old_pode_key_applies_to_all(tmp_path): {"pode": "real", ...} → pode1/2/3 모두 False
def test_load_settings_new_keys_win(tmp_path): {"pode": "real", "pode2": "mock"} → (False, True, False)
def test_save_settings_writes_only_new_keys(tmp_path): 저장 파일에 "pode" 키 없음, pode1 ~ pode3 있음
def test_network_verdict_per_pode(): 망에 /pode2/move_to만 보이고 pode2 목업 → 막음 "망에 이미 Pode2가 보입니다…", pode1 목업은 막지 않음
def test_choice_notes_any_real_pode(): Pode 하나라도 실물이면 ["실물 Pode는 로봇 쪽 도킹을 씁니다"]
def test_real_devices_order(): Choice(pode3_mock=False, phony_mock=False).real_devices() == ["pode3", "phony"]
```

- [x] **Step 2: 실패 확인** — Run: `PYTHONPATH=tools/run python -m pytest tools/run/test -q` Expected: 새 시험 FAIL(`pode1_mock` 없음)
- [x] **Step 3: 구현** — 위 Interfaces대로. 저장 파일 칸은 `pode1` · `pode2` · `pode3`(값 `mock` · `real`), 옛 `pode`는 새 칸이 없을 때만 그 값으로. 실행 창은 `DEVICES`를 다섯 줄(`Pode1` · `Pode2` · `Pode3` · `Phody` · `Phony`)로, 서버 칸 · 상태 줄의 `grid` 행 번호를 그만큼 내림.
- [x] **Step 4: 통과 확인** — 공통 pytest 둘 다 PASS(ROS 없는 셸에서도). `ruff check tools/run tools/ops` 깨끗
- [x] **Step 5: 커밋** — `feat(fleet-launcher): Pode 대수별 실물/목업 선택(사용자 12-23)`

### Task 2: 이미지 · compose · entrypoint (`docker/fleet/`)

**Files:**
- Create: `docker/fleet/Dockerfile`, `docker/fleet/compose.yaml`, `docker/fleet/entrypoint.sh`, `docker/fleet/.dockerignore`가 브리지에 있으면 같은 꼴로

**Interfaces:**
- Produces (Task 3 · 5가 씀):
  - compose 환경 칸: `IPONIC_NET`(local|real), `IPONIC_MY_DOMAIN`, `IPONIC_FLEET_DS`, `IPONIC_FLEET_DOMAIN_ID`, `IPONIC_FAKE_ROBOTS`, `IPONIC_FAKE_ARMS`(fleet만 의미), `IPONIC_UID`, `IPONIC_GID`, `IPONIC_GIT_REV`. 컨테이너 환경에 그대로 남아 운영 화면이 `docker inspect`로 읽음.
  - entrypoint 첫 인자: `fleet` | `central` | `check`. 서비스 `fleet`의 `command: ["fleet"]`, `central`의 `command: ["central"]`.
  - `check` 출력: 노드 목록, 한 줄 `---SERVICES---`, 서비스 목록(`fleet_launcher_sys.SPLIT`과 같은 글). 종료 코드 0이 아니면 실패.

- [x] **Step 1: Dockerfile** — 브리지 Dockerfile과 같은 층 순서. `package.xml` 먼저: `interfaces/fleet_interfaces pc/fleet_core pc/fleet_manager pc/estop pc/central sim/fake_robots pode/pode_fsm <pode_nav_config 경로> <pode_dock 경로> bringup/iponic_bringup`(경로는 `git ls-files '*package.xml'`로 확인해 적음), rosdep(`-t buildtool -t build -t exec`), `pc/requirements.txt`에서 이 패키지가 import하는 것만 venv에, 의존 순서대로 `colcon build --packages-select`(symlink 없이), `tools/net/net_ds.sh` · `docker/fleet/entrypoint.sh` 복사, `ENV IPONIC_REPO=/opt/iponic`, `IPONIC_GIT_REV` 빌드 뒤 층, `ENTRYPOINT`.
- [x] **Step 2: compose.yaml** — `name: iponic-fleet`, 서비스 `fleet` · `central`, 같은 `build`/`image: iponic/fleet:dev`, Global Constraints의 실행 설정, `environment`는 위 칸 + `HOME: /tmp/home`, `ROS_LOG_DIR: /tmp/home/.ros/log`, 볼륨 `${HOME}/.ros:/tmp/home/.ros`, `${HOME}/iponic_logs/comm:/tmp/home/iponic_logs/comm`. `stop_grace_period`는 `fleet` 20s, `central` 15s(설계 12장 빌더 몫, 실행 창 정지 20초에 맞춤).
- [x] **Step 3: entrypoint.sh** — `set -euo pipefail`. `source /opt/ros/jazzy/setup.bash`, `install/setup.bash`. 망: `IPONIC_NET=local`이면 `FLEET_DOMAIN_ID=$IPONIC_MY_DOMAIN FLEET_LOCAL=1 source tools/net/net_ds.sh`, `real`이면 `FLEET_DS=$IPONIC_FLEET_DS FLEET_DOMAIN_ID=${IPONIC_FLEET_DOMAIN_ID:-6} source …`, 그 밖이면 "IPONIC_NET이 local · real이 아닙니다"로 끝냄(브리지 entrypoint와 같은 문구 꼴). 첫 줄 알림 `주행 관제 컨테이너: <모드>, 도메인 $ROS_DOMAIN_ID, 서버 …, 커밋 $IPONIC_GIT_REV`. 모드별 `exec`: `fleet` → `ros2 launch iponic_bringup estop_it.launch.py fake_robots:="$IPONIC_FAKE_ROBOTS" fake_arms:="$IPONIC_FAKE_ARMS"`, `central` → `ros2 run central central`, `check` → `fleet_launcher_sys.Probe.network`의 두 목록 명령(`--no-daemon --spin-time 4`, 숨은 서비스 포함)과 `---SERVICES---` 출력.
- [x] **Step 4: 확인** — Run: `docker compose -f docker/fleet/compose.yaml config -q` (필요한 환경 값을 가짜로 넣고) → 오류 없음. `IPONIC_UID=$(id -u) IPONIC_GID=$(id -g) docker compose -f docker/fleet/compose.yaml build` → 성공, 걸린 시간 기록. `docker run --rm --entrypoint bash iponic/fleet:dev -c 'source /opt/ros/jazzy/setup.bash && source install/setup.bash && ros2 pkg list'`에 Step 1 패키지가 모두 보임.
- [x] **Step 5: 커밋** — `feat(fleet-docker): 주행 관제 · central 이미지와 compose(사용자 12-23)`

### Task 3: `tools/run/fleet_docker.sh` · 셸 시험

**Files:**
- Create: `tools/run/fleet_docker.sh`, `docker/fleet/test_fleet_docker.sh`

**Interfaces:**
- Consumes: Task 2 compose 칸 · entrypoint 모드.
- Produces (Task 5가 부름):

```
fleet_docker.sh <local|real> up fleet [-d] [--fake-robots "<podeN…>|none"] [--fake-arms "<…>|none"] [--confirmed-real-devices]
fleet_docker.sh <local|real> up central [-d]
fleet_docker.sh <local|real> check            # 망 검사 출력(entrypoint check), 이미지 없으면 빌드
fleet_docker.sh down <fleet|central>
fleet_docker.sh logs <fleet|central> [-f]
```
  - 환경에서 읽는 값: `IPONIC_MY_DOMAIN`(local 필수), `FLEET_DS`(real 필수, `IP:포트` 하나), `FLEET_DOMAIN_ID`(real, 없으면 6).
  - 함수 접두사 `fd_`, 파싱 결과 변수 `FD_NET` · `FD_ACTION` · `FD_SERVICE` · `FD_DETACH` · `FD_FAKE_ROBOTS` · `FD_FAKE_ARMS` · `FD_CONFIRMED_REAL_DEVICES`(시작값 0, 바깥 환경 무시).
  - `--fake-robots` 기본 `"pode1 pode2 pode3"`, `--fake-arms` 기본 `"arm_left arm_right arm_ship"`(모두 목업).

- [x] **Step 1: 실패하는 셸 시험** — 브리지 시험의 `t_eq` · `t_has` · `bd_call` 도우미 꼴을 따름(`fd_call`). 고정할 것:
  - 파싱: `local up fleet -d` → `local|up|fleet|1|pode1 pode2 pode3|arm_left arm_right arm_ship|0`, `real up fleet --fake-robots "pode2" --fake-arms none --confirmed-real-devices` → `real|up|fleet|0|pode2|none|1`, `local up central` → 서비스 central, `down central`, `logs fleet -f`, `real check`.
  - 거절(쓰는 법 오류, 종료 2): 서비스 없음, `up central --fake-robots pode1`, `--fake-robots "pode4"`, `--fake-robots "pode1 pode1"`, `--fake-arms "arm_left"`(오른쪽 없이), `--confirmed-real-devices` 두 번, `--confirmed-real-devices=1`.
  - `t_fake_robots_rejects_injection`: `--fake-robots 'pode1;rm -rf /'` · `'$(id)'` → 종료 2, compose 안 불림.
  - `local up fleet --fake-robots pode2 pode3`처럼 pode1을 실물로 고르면 → "개인 망(local)에서는 실물 장치를 쓸 수 없습니다" 종료 1.
  - 실물 장치 확인: 실물이 있고 터미널 아님 · 인자 없음 → 종료 1 "실물 장치를 움직입니다: Pode1 … 터미널에서 실행하거나 운영 화면에서 켜세요", 인자 있음 → 알림 줄 + `(--confirmed-real-devices 인자로 확인함)` 후 compose 부름, 바깥 `FD_CONFIRMED_REAL_DEVICES=1`로는 안 됨, 실물이 없으면 인자가 있어도 질문 · 알림 없음.
  - `real`인데 `FLEET_DS` 없음 · 모양 틀림 → 종료 1. `local`인데 `IPONIC_MY_DOMAIN` 없음 · `6` → 종료 1.
  - compose 호출 모양(가짜 `docker`): `up fleet -d` → `docker compose -f …/docker/fleet/compose.yaml up --build -d fleet`, 환경에 `IPONIC_FAKE_ROBOTS` · `IPONIC_FAKE_ARMS` · `IPONIC_NET` · `IPONIC_FLEET_DS`. `down central` → `stop central` 다음 `rm -f central`(다른 서비스 안 건드림, `down` 안 씀). `check` → `run --rm --build fleet check`.
- [x] **Step 2: 실패 확인** — Run: `bash docker/fleet/test_fleet_docker.sh` Expected: 스크립트 없음으로 FAIL
- [x] **Step 3: 구현** — `bridge_docker.sh`의 구조(루트 찾기, docker 확인, uid/gid, `IPONIC_GIT_REV`, 신호 처리, `-d` 아닐 때 기다리기)를 따름. 실물 장치 = 기본 전체 목록에서 `--fake-robots` · `--fake-arms`에 빠진 장치. 이름 표시는 `Pode1` · `Pode2` · `Pode3` · `작업셀 팔(Phody)` · `출고 팔(Phony)`.
- [x] **Step 4: 통과 확인** — 셸 시험 둘(fleet · bridge) 실패 0
- [x] **Step 5: 커밋** — `feat(fleet-docker): fleet_docker.sh — 켜기 · 끄기 · 망 검사, 실물 장치 확인 인자`

### Task 4: `ops_core` — 새 조작 · 상태 · 막는 조건

**Files:**
- Modify: `tools/ops/ops_core.py`
- Test: `tools/ops/test/test_ops_core.py`

**Interfaces:**
- Consumes: Task 1 `Choice` · `DEVICE_KEYS` · `DEVICE_LABELS` · `check_server`.
- Produces:

```python
FLEET_CONTAINER = "iponic-fleet-fleet-1"; CENTRAL_CONTAINER = "iponic-fleet-central-1"
@dataclass(frozen=True)
class BridgeState: ...지금 칸 + server: str | None = None          # 컨테이너 IPONIC_FLEET_DS(real일 때)
@dataclass(frozen=True)
class FleetState:
    status: str                       # Status 값 글, Health.EXTERNAL.value, Health.UNKNOWN.value
    external: tuple[str, ...]; last_choice: Choice | None
    net: str | None = None; server: str | None = None
    running: Choice | None = None     # 컨테이너가 도는 값(서버 칸 포함)
@dataclass(frozen=True)
class CentralState: health: Health; net: str | None; server: str | None; external: tuple[str, ...]
@dataclass(frozen=True)
class OpsState: db; bridge; fleet; central: CentralState; ds_addr: str; ds_ok: bool | None; ds_locked: bool
                 estop_port_busy: bool | None; read_at: float    # 8100, None = 못 읽음
@dataclass(frozen=True)
class Action:
    target: str; verb: str; net: str | None = None; confirmed: bool = False
    server: str | None = None
    devices: tuple[tuple[str, str], ...] | None = None   # DEVICE_KEYS 순서, 값 "mock"|"real"
def choice_of(a: Action) -> Choice                     # devices · server → Choice
def same_net_reasons(target: str, net: str, server: str | None, s: OpsState) -> list[str]
REAL_DEVICES_QUESTION = "실물 장치를 움직입니다: {names}. 계속할까요?"
FLEET_STOP_NO_ANSWER = "브리지가 응답하지 않아 운반 중인지 모릅니다. 그래도 끌까요?"
CENTRAL_NOT_RUNNING = "주문 처리(central)가 실행 중이 아니라 주문이 흐르지 않습니다"
def blockers(a, s, env, secrets_present) -> tuple[list[str], str | None]   # 시그니처 그대로
def start_notes(a: Action, s: OpsState) -> list[str]   # 막지 않는 알림(지금은 CENTRAL_NOT_RUNNING 하나)
```
  - `parse_action` 허용: `bridge` · `db`(지금), `fleet` · `central`의 `start` · `stop`. 본문 키 `target verb net confirmed server devices`. `start`에서 `net=real`이면 `server` 필수(`check_server` 오류 글 그대로 돌려줌), `local`이면 `server`가 있으면 거절. `fleet start`만 `devices` 필수(다섯 키, 값 `mock`·`real`), 그 밖에 `devices`가 있으면 거절. 브리지 `real start`도 이제 `server` 필수.
  - `history_record`: 칸에 `server` · `devices`(없으면 `None`) 더함.
  - `state_json`: `central`, `ds.locked` 더함.

- [x] **Step 1: 실패하는 시험** — `st()` 도우미에 `central` · `fleet_net` · `fleet_server` · `bridge_server` · `ds_locked` 칸을 더함. 고정할 것:

```python
def test_parse_fleet_start(): {"target":"fleet","verb":"start","net":"real","server":"10.0.0.5:11811","devices":{...5키...}} → Action(..., server="10.0.0.5:11811", devices=(("pode1","mock"),…))
def test_parse_fleet_start_missing_device(): 키 넷 → "허용되지 않은 조작입니다"
def test_parse_fleet_start_bad_device_value(): "maybe" → 거절
def test_parse_real_needs_server(): bridge · central · fleet 모두 server 없으면 "디스커버리 서버 주소를 넣으세요(IP:포트)"
def test_parse_local_rejects_server(): 거절
def test_parse_central_rejects_devices(): 거절
def test_fleet_start_local_real_device_blocked(): ["개인 망(local)에서는 실물 장치를 쓸 수 없습니다(Pode1)"]
def test_fleet_start_blocked_by_external(): fleet external=("iponic-fleet",) → ["호스트에서 띄운 주행 관제가 돌고 있습니다(iponic-fleet). 그 세션을 먼저 끄세요"]
def test_fleet_start_blocked_when_running(): ["주행 관제가 이미 켜져 있습니다"]
def test_fleet_start_blocked_by_other_server(): 브리지 real server A, 주행 관제 real server B → ["이미 켜진 브리지(실물 망 A)와 망 · 주소가 다릅니다. 같은 망 · 주소로 켜세요"]
def test_fleet_start_blocked_by_other_net(): 브리지 local, 주행 관제 real → 같은 글 꼴("개인 망")
def test_fleet_start_estop_port_busy(): 비상정지 포트 사용 중 → ["비상정지 포트 8100을 다른 프로그램이 쓰고 있습니다"]  # OpsState에 estop_port_busy: bool|None 칸, None이면 "…확인하지 못했습니다"
def test_fleet_start_real_devices_asks(): 실물 pode1 · phony, 까닭 없음 → ([], "실물 장치를 움직입니다: Pode1, 출고 팔(Phony). 계속할까요?"); confirmed → ([], None)
def test_fleet_start_all_mock_no_question(): ([], None)
def test_central_start_blocked_by_external(): ["호스트에서 띄운 주문 처리(central)가 돌고 있습니다(iponic-local). 그 세션을 먼저 끄세요"]
def test_central_start_blocked_when_running(): ["주문 처리(central)가 이미 켜져 있습니다"]
def test_fleet_stop_blocked_when_run(): work_state RUN → ["서비스가 실행 중입니다(RUN). 관리자 화면에서 [서비스 정지]를 먼저 누르세요"]
def test_central_stop_paused_ok(): ([], None)
def test_fleet_stop_no_answer_asks(): 브리지 work_state None → ([], FLEET_STOP_NO_ANSWER)
def test_fleet_stop_external_refused(): ["호스트에서 띄운 주행 관제는 운영 화면에서 끄지 않습니다"]
def test_fleet_stop_when_off(): ["주행 관제 컨테이너가 켜져 있지 않습니다"]
def test_bridge_real_uses_action_server(): REAL_WARNING의 서버 자리가 a.server
def test_bridge_start_blocked_by_other_server(): 주행 관제 real A가 켜져 있고 브리지 real B → 같은 망 글("이미 켜진 주행 관제(…)")
def test_start_notes_central_not_running(): fleet start, central health STOPPED → [CENTRAL_NOT_RUNNING]
def test_history_record_fields(): set(rec) == {"at","user","target","verb","net","server","devices","ok","detail"}
def test_state_json_central_and_lock(): rec["central"]["health"] == "꺼짐", rec["ds"]["locked"] is False
```
  - 기존 `test_history_record_has_no_env` · `test_bridge_real_*`는 새 칸에 맞춰 고침(브리지 real은 `server` 필수).
- [x] **Step 2: 실패 확인** — 공통 ops pytest, 새 시험 FAIL
- [x] **Step 3: 구현** — 막는 순서: 이미 켜짐 → 확인 불가 → 외부 실행(그 까닭 하나만) → 그 밖을 쌓아 모두(포트, 망 · 도메인, `local` 실물, 같은 망). 같은 망 글의 망 이름은 "개인 망" · "실물 망 <주소>". 확인 질문은 까닭이 없을 때만. `real` 디스커버리 TCP 응답과 망 검사는 여기서 하지 않음(입출력, Task 5 · 6).
- [x] **Step 4: 통과 확인** — PASS, ruff 깨끗
- [x] **Step 5: 커밋** — `feat(ops): 주행 관제 · central 조작 판단 — 장치 선택 · 같은 망 · 끄기 조건`

### Task 5: `ops_sys` — 컨테이너 상태 · 망 검사 · 명령

**Files:**
- Modify: `tools/ops/ops_sys.py`
- Test: `tools/ops/test/test_ops_sys.py`

**Interfaces:**
- Consumes: Task 3 명령, Task 4 자료형.
- Produces:

```python
class OpsProbe:
    def read_state(self, env) -> OpsState                         # fleet · central · ds_locked · estop_port_busy(ss 8100, 브리지 포트와 같은 방법) 더함
    def server_ok(self, addr: str) -> bool                        # tcp_ok(addr, 1.0)
    def network_blockers(self, a: Action, env) -> list[str]       # real의 fleet · central start만. 그 밖은 []
    def run_action(self, a: Action, env) -> tuple[bool, str]      # 새 조작 넷 + 브리지 real에 FLEET_DS
    def logs(self, target: str) -> str                            # "central" 더함
```
  - 컨테이너 읽기: `docker inspect -f '{{.State.Status}}|{{.State.Pid}}|{{.State.StartedAt}}|{{range .Config.Env}}{{println .}}{{end}}' <이름>`. "no such object"는 없음(꺼짐).
  - 주행 관제 상태: 컨테이너 running이면 `descendants([Pid], procs)` 안의 `fleet_manager_node` · `estop_node`로 `Observation(True, …, age_s=now-StartedAt)` → `status_from(obs, None, now).value`. 컨테이너가 없고 밖에 주행 관제 · 비상정지가 돌면 `"외부 실행"`. `running`은 환경 `IPONIC_FAKE_ROBOTS` · `IPONIC_FAKE_ARMS` · `IPONIC_FLEET_DS`로 만든 `Choice`.
  - 외부: 주행 관제 · 비상정지 · central 프로세스(`is_exe(argv, "central")`) 가운데 해당 컨테이너 Pid의 자손이 아닌 것 → 주인 tmux 세션 이름, 없으면 `프로세스 <pid>`. 실행 창 세션 `iponic-fleet`도 외부.
  - `ds_addr`: 켜진 `real` 컨테이너(브리지 · central · 주행 관제)의 주소가 있으면 그것과 `ds_locked=True`, 없으면 실행 창 저장 파일의 `server`, 그것도 없으면 `default_server(repo)`. `ds_ok = tcp_ok(ds_addr)`.
  - `network_blockers`: `fleet_docker.sh real check`를 `FLEET_DS=a.server`로 부름(시간 한도 900초, 첫 빌드 포함). 실패 · 시간 초과 → `[NET_ERROR 꼴 글]`. 주행 관제: `network_verdict(nodes, services, choice_of(a))`의 막는 까닭. central: 노드 `/central`이 보이면 `["망에 이미 주문 처리(central)가 떠 있습니다(다른 PC일 수 있음). 먼저 그쪽을 끄세요"]`.
  - `run_action` 명령: 설계 6-1 표 그대로. 환경은 `env` 복사본에 `real`이면 `FLEET_DS=a.server`를 더함(다른 값은 더하거나 빼지 않음). 주행 관제 켜기가 성공하면 `save_settings(home/SETTINGS_REL, choice_of(a))`. 시간 한도 900초.

- [x] **Step 1: 실패하는 시험** — 기존 가짜 실행기 · 가짜 /proc 도우미에 컨테이너 inspect 답을 더함. 고정할 것:

```python
def test_fleet_container_on(): inspect running|Pid 700|…, /proc에 700 자손 fleet_manager_node · estop_node → fleet.status "켜짐", net/server/running 읽힘
def test_fleet_container_starting(): 자손에 estop만, StartedAt 10초 전 → "켜는 중"
def test_host_launcher_fleet_is_external(): 컨테이너 없음, tmux iponic-fleet 자손 fleet_manager_node → status "외부 실행", external ("iponic-fleet",)
def test_container_fleet_not_external(): 컨테이너 자손 프로세스는 external에 없음
def test_central_container_and_external(): central 컨테이너 running → RUNNING; tmux iponic-local 자손 central → EXTERNAL ("iponic-local",)
def test_ds_locked_by_running_real_bridge(): 브리지 env IPONIC_NET=real IPONIC_FLEET_DS=A → ds_addr A, ds_locked True
def test_ds_from_saved_settings(): 저장 파일 server B, real 컨테이너 없음 → ds_addr B, locked False
def test_network_blockers_fleet_seen(): check 출력에 /fleet_manager → ALWAYS_NODES 글
def test_network_blockers_central_seen(): check 출력 노드 /central → central 글
def test_network_blockers_local_skipped(): net local → [], check 안 부름
def test_network_blockers_check_failure(): check 종료 1 → 한 줄 까닭
def test_run_fleet_start_command(): [fd,"real","up","fleet","-d","--fake-robots","pode2 pode3","--fake-arms","arm_ship","--confirmed-real-devices"], env에 FLEET_DS
def test_run_fleet_start_all_mock_no_flag(): confirmed True여도 실물 없으면 --confirmed-real-devices 없음
def test_run_fleet_start_saves_settings(): 성공 뒤 저장 파일 pode1 == "real" 등
def test_run_central_start_and_stop(): [fd,"local","up","central","-d"], [fd,"down","central"]
def test_run_bridge_real_passes_server(): env FLEET_DS == a.server (운영 화면 셸의 FLEET_DS를 덮음)
def test_logs_central(): ["bash","-c","docker logs --tail 200 iponic-fleet-central-1 2>&1"]
```
- [x] **Step 2: 실패 확인**
- [x] **Step 3: 구현** — 위 Interfaces대로. `fleet_docker.sh` 경로는 `repo / "tools/run/fleet_docker.sh"`.
- [x] **Step 4: 통과 확인** — PASS, ruff 깨끗. 이 PC에서 `read_state` 한 번(읽기만) 돌려 컨테이너 없음 · 외부 없음이 맞게 나오는지 확인
- [x] **Step 5: 커밋** — `feat(ops): 주행 관제 · central 컨테이너 상태 · 망 검사 · 명령`

### Task 6: `ops_web` · 화면

**Files:**
- Modify: `tools/ops/ops_web.py`, `tools/ops/static/index.html`, `ops.js`, `ops.css`
- Test: `tools/ops/test/test_ops_web.py`

**Interfaces:**
- Consumes: Task 4 · 5.
- 판단 순서(`decide`, 잠금 안): `blockers` → 까닭이 없고 `real`이면 `probe.server_ok(a.server)`가 거짓일 때 `"디스커버리 서버(<주소>)가 응답하지 않습니다"` → 그래도 없고 `fleet`·`central` `start`면 `probe.network_blockers(a, env)` → 까닭이 있으면 `{"blocked": …}`, 없으면 질문 → 없으면 실행. 응답에 `"notes": start_notes(a, s)`를 함께 실음(202 · 질문 응답 모두).
- `LOG_TARGETS`에 `central`.

- [x] **Step 1: 실패하는 시험**

```python
def test_fleet_start_real_runs_network_check_then_asks(): 가짜 probe network_blockers [] , 실물 장치 → {"confirm": "실물 장치를 움직입니다: …"}; network_blockers 호출 1회
def test_fleet_start_network_blocked(): network_blockers ["망에 이미 주행 관제가…"] → {"blocked": [...]}, run_action 안 불림, 질문 없음
def test_real_server_unreachable_blocked(): server_ok False → {"blocked": ["디스커버리 서버(10.0.0.5:11811)가 응답하지 않습니다"]}, network_blockers 안 불림
def test_central_start_local_accepts(): 202, run_action Action("central","start","local")
def test_start_notes_in_response(): central 꺼짐에서 fleet start → 202 본문 notes == [CENTRAL_NOT_RUNNING]
def test_logs_central(): 200
def test_page_has_central_and_fleet_controls(): "/"의 보이는 글에 "Pode1" · "Pode2" · "Pode3" · "출고 팔(Phony)" · "[실행]" 대신 버튼 글 "실행" · "정지"가 주행 관제 · 주문 처리 칸에 있음, 보이는 글에 fleet · estop 없음(기존 시험 유지)
```
- [x] **Step 2: 실패 확인**
- [x] **Step 3: 구현** — 화면(설계 6-6 그림): 주문 처리(central) 칸에 단계 · 망 고르기 · [실행] · [정지] · [로그], 주행 관제 칸에 망 · 장치 다섯 고르기 · [실행] · [정지] · [로그] · "실행 중:" 줄, 디스커버리 서버 칸에 주소 입력란(`ds.locked`면 읽기 전용, 값은 `ds.addr`). 켜져 있는 칸의 고르기는 지금 도는 값으로 잠금. 모든 켜기 요청은 망이 `real`이면 입력란 값을 `server`로 보냄(브리지 포함). `notes`는 메시지 칸에 한 줄씩. 조작 이름 표시에 central · 주행 관제 더함, 이력의 `devices`는 "실물: Pode1, 출고 팔(Phony)" 꼴(모두 목업이면 "모두 목업").
- [x] **Step 4: 통과 확인** — PASS, ruff, `node --check tools/ops/static/ops.js`. 운영 화면을 띄워 브라우저로 열고(조작은 누르지 않음) 콘솔 오류 없음 · 칸 배치 확인 뒤 서버 끔
- [x] **Step 5: 커밋** — `feat(ops): 운영 화면 — 주행 관제 · central 실행 · 정지와 디스커버리 주소 입력`

### Task 7: 문서 · 손 확인

**Files:**
- Modify: `docs/설계/설계_검토_사항.md`(Q-30 덧붙임, 판 올림 · 변경 이력), `docs/superpowers/specs/2026-12-22-lan-container-operations-design.md`(v0.4), `docs/superpowers/specs/2026-12-18-fleet-launcher-design.md`(v0.6), `tools/ops/README.md`, `CLAUDE.md` · `AGENTS.md`(안내판 한 줄: 주행 관제 · central 컨테이너 → `docker/fleet/README.md`)
- Create: `docker/fleet/README.md`
- 커밋하지 않음: 로드맵(`reports/스프린트_8회차/주문-운영-로드맵.md`, U8-10 닫음 · U8-12 바뀜), 박정욱 님 협의 초안(항목 추가)

- [x] **Step 1: 문서** — 설계 10장 목록대로(Q-30 덧붙임에 "협의 대신 PR 리뷰로 확인(사용자 12-23)", LAN v0.4는 6장 2번 · 3번, 3-1 · 3-2, 2장 표, R-3 줄). `docker/fleet/README.md`: 무엇 · 띄우기(운영 화면이 기본, 스크립트 직접 쓰기는 실행 전 검사를 건너뜀) · `local`/`real` · 실물 장치 확인 · 붙이는 폴더 · 첫 빌드 시간 · 셸 시험 명령. `tools/ops/README.md`: 할 수 있는 것 표에 두 줄, 운영 순서(설계 8장), tmuxp와 섞지 않음(설계 9장).
- [x] **Step 2: 확인** — 공통 pytest 둘(ROS 없는 셸) · 셸 시험 둘 · ruff · `diff CLAUDE.md AGENTS.md`가 3행만 다름
- [ ] **Step 3: 손 확인(사용자와, 설계 11장)**
  1. 운영 화면에서 DB → 브리지 `local` → central `local` → 주행 관제 `local`(모두 목업) 켜기. central 단계 "실행 중", 주행 관제 "켜짐".
  2. 주행 관제 `local`에서 Pode1을 실물로 고르면 막힘. 브리지가 `local`인데 주행 관제를 `real`로 켜면 막힘.
  3. 주문 한 건 출고 완료(시험 모드 DB).
  4. `RUN` 동안 주행 관제 · central 끄기 막힘 → [서비스 정지] → 주행 관제 · central · 브리지 끔. `~/.ros/estop_state.json` · `~/iponic_logs/comm` 남음.
  5. 실행 창으로 주행 관제를 켠 채 운영 화면에서 "외부 실행" · 켜기 막힘.
  6. (학원 망, 박정욱 님 일정) `real` + 실물 Pode 하나: 확인 창 → 켜짐 → 끔.
- [x] **Step 4: 커밋** — `docs: 주행 관제 · central 컨테이너 — Q-30 · LAN 설계 v0.4 · 실행 창 설계 v0.6 · README`
