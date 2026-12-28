# 비상정지를 브리지와 함께 · 비상정지 주소 자동 전달 · 세우기 노드 연결 표시 구현 계획 (TT-185)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 브리지 컨테이너가 비상정지 노드를 함께 띄우고, 운영 화면이 비상정지 주소를 넘기고 세우기 노드 연결 상태를 보이게 한다.

**Architecture:** 브리지 entrypoint가 비상정지 · 브리지 두 자식을 띄워 하나가 끝나면 둘 다 끝낸다. 주행 관제 launch는 `with_estop:=false`로 비상정지를 빼고 띄운다. 운영 화면은 브리지 컨테이너 자손에서 비상정지를 읽고, 켜기 · 끄기 검사와 알림을 브리지 기준으로 옮긴다.

**Tech Stack:** bash entrypoint(+셸 시험), ROS 2 Jazzy launch(Python), Docker compose, 운영 화면 Python 3(표준 라이브러리) + 바닐라 JS, pytest.

**Spec:** `docs/superpowers/specs/2026-12-28-estop-with-bridge-design.md` (v0.4. v0.3을 사용자 12-28 승인(커밋 `40f597e6`), v0.4는 이 계획 검토의 사용자 결정 반영)

**작업 위치:** worktree `/home/ane/dev_ws/roscamp-estop-bridge`, 브랜치 `feat/estop-in-bridge` (기준 `origin/dev` `068e3ffc`)

## Global Constraints

- 문서 · 주석 · 화면 문구는 한국어. 화면 문구에 내부 이름(fleet 등)을 쓰지 않음.
- `pc/estop` · `pc/service_bridge` · `pc/fleet_manager` · `pc/fleet_core` 코드와 `contract.yaml`은 고치지 않음.
- 호스트 실행 창(`tools/run/fleet_launcher*.py` 동작) · tmuxp 동작은 바뀌지 않음. `estop_it.launch.py`의 `with_estop` 기본값은 `true`.
- 비상정지 HTTP 포트 기본 `8100`(`IPONIC_ESTOP_PORT`), 상태 파일 컨테이너 경로 `/run/iponic_ros/estop_state.json`, 붙이기 `${HOME}/.ros:/run/iponic_ros`(`/tmp/home` 아래 금지).
- 비상정지 명령: `$repo/install/estop/lib/estop/estop_node --ros-args -p http_host:=0.0.0.0 -p http_port:=<IPONIC_ESTOP_PORT> -p state_file:=/run/iponic_ros/estop_state.json` (`ros2 run`을 거치지 않음: TERM을 노드에 넘기지 않음, 검토 1)
- 끝 규칙: 둘 중 먼저 끝난 쪽의 코드로 컨테이너 종료, 남은 쪽은 TERM → 10초 → KILL(`ep__forward`와 같음). 끄기 신호(TERM · INT)는 두 자식에 함께 보내고 공통 10초 뒤 남은 것만 KILL. 비상정지가 먼저 끝나면 `entrypoint: 비상정지가 끝나 브리지도 끕니다(코드 N)`.
- 주소: `real` = `http://<ip route get <서버 호스트>의 src>:<포트>/estop`, `local` = `http://127.0.0.1:<포트>/estop`. 우선순위 `IPONIC_BRIDGE_ARGS`의 `estop_url:=` > 자동 계산. 셸에 남은 `IPONIC_ESTOP_URL`은 넘기는 env에서 지움(사용자 12-28).
- 포트: 운영 화면 셸의 `IPONIC_ESTOP_PORT`(빈 값 = 8100)를 점유 검사 · 거절 문구 · 주소에 함께 씀. 1 ~ 65535 정수가 아니면 브리지 켜기 거절 `운영 화면을 띄운 셸의 IPONIC_ESTOP_PORT는 1 ~ 65535의 정수여야 합니다`.
- 비상정지 준비: 브리지 스냅샷 `work_state.estop.active`가 `true` · `false` = 준비됨, `null` = 미확인(사용자 12-28). entrypoint는 `http://`·`https://`로 시작하고 빈칸 없는 값만 받음.
- 화면 문구(설계 그대로):
  - `관리자 화면 [비상정지] 주소가 없습니다. 브리지를 운영 화면에서 다시 켜세요`
  - `[비상정지] 주소가 이 PC 안 주소입니다. 다른 PC의 관리자 화면에서는 동작하지 않습니다`
  - `호스트에서 띄운 비상정지가 돌고 있습니다(<세션>). 그 세션을 먼저 끄세요`
  - `망에 이미 비상정지가 떠 있습니다(다른 PC일 수 있음). 먼저 그쪽을 끄세요`
  - `비상정지가 켜져 있지 않습니다. 브리지를 먼저 켜세요`
  - `비상정지가 아직 준비되지 않았습니다. 잠시 뒤 다시 누르세요`
  - `주행 관제가 켜져 있습니다. 주행 관제를 먼저 끄세요`
  - `주행 관제 상태를 확인하지 못해 브리지를 끄지 않습니다`
  - `비상정지가 꺼졌습니다. 관리자 화면 [비상정지]가 동작하지 않습니다. 주행 관제를 끄고 브리지부터 다시 켜세요`
  - `세우기 노드 상태 모름` · `세우기 노드 연결 안 됨` · `세우기 노드 연결됨(<fsm_state>)`
- 빌드 확인은 `cd ~/iponic_ws && colcon build`(symlink 없이). ROS 없는 pytest 수집도 통과해야 함(CI는 ROS 없이 돎).
- 커밋 전: decision-scout 결과를 보이고 `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` 뒤 커밋. 파일은 이름으로 `git add`. 꼬리말 `Co-Authored-By: <실제 작업 모델> <noreply@anthropic.com>`.

## 계획에서 정한 것 (설계가 남긴 몫과 설계와 다른 표현)

- **R-1 브리지 "이상" 표시:** 새 `Health` 값을 만들지 않는다. `Health`는 끄기 · DB 끄기 · 같은 망 검사가 `RUNNING`을 비교하므로 값을 늘리면 브리지를 끌 수 없게 된다. 대신 `estop_readiness`(Task 4)가 `꺼짐`이면 브리지 칸에 `비상정지가 꺼져 있습니다(이상)` 알림을 내고 카드를 나쁨 색으로 칠한다(Task 6).
- **R-2 주행 관제 외부 실행 판단:** `_outside`에 `FLEET_EXE`만 넘긴다. 호스트 실행 창은 `fleet_manager_node`로 이미 잡히고, 브리지의 비상정지는 세지 않게 된다(설계 5-2의 "브리지 자손 빼기"와 같은 결과).
- **R-3 `Observation`의 비상정지 칸:** 컨테이너 주행 관제는 `Observation(True, fleet, True, age)`로 넘긴다(비상정지 필요 없음 = 늘 참). `status_from`은 그대로.
- **R-4 비상정지 HTTP 포트 기다림:** 기다리지 않는다. launch도 "프로세스 시작 뒤"만 기다렸고, 브리지는 [비상정지]를 누를 때 주소를 부른다.
- **R-5 `bridge_docker.sh`:** 환경 전달은 고치지 않는다. compose는 부른 셸의 환경을 그대로 받으므로 `IPONIC_ESTOP_URL` · `IPONIC_ESTOP_PORT`가 운영 화면 env에서 바로 넘어간다. 이미지 입력 목록 `BD_IMAGE_PATHS`에만 `pc/estop`을 더한다(검토 6).

## Review Focus

1. **끄기 신호 중 두 자식:** `docker stop`(TERM)이 왔을 때 실제 비상정지 노드와 브리지가 모두 TERM을 받고, 공통 10초 안에 끝나야 한다 → Task 1 신호 시험(가짜 노드가 TERM 받음을 기록).
2. **`check_db` 대기 중 끄기:** 비상정지를 띄우기 전이므로 지금처럼 끝나야 하고 비상정지 프로세스가 남지 않아야 한다 → Task 1.
3. **`ip route get`이 실패하거나 서버 칸이 비었을 때:** 셸에 옛 `IPONIC_ESTOP_URL`이 있어도 주소 없이 브리지를 켠다(4-3 알림으로 드러남). 예외로 켜기가 막히면 안 된다 → Task 5.
4. **브리지 스냅샷을 못 읽을 때:** 주소 알림 · 세우기 노드 표시가 잘못된 단정을 내지 않는다(주소 알림 없음, 세우기 노드 "상태 모름") → Task 4 · 5.
5. **주행 관제 상태를 못 읽을 때 브리지 끄기:** 켜져 있을지 모르므로 거절한다 → Task 4.

---

### Task 1: 브리지 이미지 · entrypoint · compose에 비상정지

**Files:**
- Modify: `docker/bridge/Dockerfile` (package.xml 복사 · rosdep `--from-paths` · 빌드 층에 `pc/estop`)
- Modify: `docker/bridge/entrypoint.sh` (`ep_run_bridge`, 새 함수)
- Modify: `docker/bridge/compose.yaml` (환경 2개, 볼륨 1개)
- Modify: `docker/bridge/test_bridge_docker.sh`
- Modify: `docker/bridge/README.md`
- Modify: `tools/run/bridge_docker.sh` (`BD_IMAGE_PATHS`에 `pc/estop`)

**Interfaces:**
- Produces (entrypoint 함수, 시험이 `ep_call`로 부름):
  - `ep_check_estop_port` — `IPONIC_ESTOP_PORT`(빈 값 = 8100)가 1 ~ 65535 정수가 아니면 `ep_err` 후 1. 전역 `EP_ESTOP_PORT`를 정함.
  - `ep_estop_url_args` — 표준 출력에 `-p` 줄과 `estop_url:=<값>` 줄(두 줄) 또는 아무것도 없음. 규칙: `IPONIC_ESTOP_URL`이 비었거나 `IPONIC_BRIDGE_ARGS`에 `estop_url:=`이 있으면 출력 없음. 값이 `^https?://[^[:space:]]+$`가 아니면 `ep_err "IPONIC_ESTOP_URL은 http:// 또는 https://로 시작하고 빈칸이 없어야 합니다"` 후 1.
  - `ep_wait_pair <estop 명령…> -- <bridge 명령…>` — 두 자식을 띄워 `wait -n`, 먼저 끝난 코드로 return. 남은 자식은 TERM → 10초 → KILL. 끄기 신호는 두 자식에 함께 보내고 공통 10초 뒤 남은 것만 KILL, 130 · 143으로 끝냄.
- 컨테이너 환경: `IPONIC_ESTOP_PORT`, `IPONIC_ESTOP_URL`.

- [ ] **Step 1: 셸 시험을 먼저 쓴다** (`test_bridge_docker.sh`, 기존 `t_eq` · `t_has` · `ep_call` · 가짜 python 방식). 시험용 `IPONIC_REPO` 아래 `install/estop/lib/estop/estop_node`에 가짜 노드를 두어 부른 인자를 `$T/estop.log`에 남기고, `FAKE_ESTOP_RC` · `FAKE_ESTOP_SLEEP` · `FAKE_ESTOP_IGNORE_TERM`을 따르며 TERM을 받으면 `$T/estop.term`에 적게 한다. 경우:
  - Dockerfile: `t_has "rosdep 경로" "--from-paths interfaces/fleet_interfaces pc/fleet_core pc/service_bridge pc/estop"`, `colcon build --packages-select estop` 있음, `COPY pc/estop pc/estop` 있음.
  - compose: `IPONIC_ESTOP_PORT: ${IPONIC_ESTOP_PORT:-8100}`, `IPONIC_ESTOP_URL: ${IPONIC_ESTOP_URL:-}`, `${HOME}/.ros:/run/iponic_ros` 있음, `/tmp/home/.ros` 없음.
  - `ep_check_estop_port`: 빈 값 → 0 · `EP_ESTOP_PORT=8100`; `8101` → 0; `0` · `65536` · `abc` → 1.
  - `ep_estop_url_args`: `IPONIC_ESTOP_URL=http://192.168.2.19:8100/estop` → 두 줄 `-p` / `estop_url:=http://192.168.2.19:8100/estop`; `IPONIC_BRIDGE_ARGS="-p estop_url:=http://x/estop"`이면 빈 출력; `ftp://x` · `"http://a b"` → 1.
  - `ep_run_bridge` 정상: `estop.log`에 `--ros-args -p http_host:=0.0.0.0 -p http_port:=8100 -p state_file:=/run/iponic_ros/estop_state.json`, `python.log`의 브리지 줄 끝에 `-p estop_url:=…`(URL 줄 있을 때), 사용자 `IPONIC_BRIDGE_ARGS`가 그 뒤.
  - 비상정지가 먼저 끝남(`FAKE_ESTOP_RC=3`, 브리지는 잠듦) → `ep_run_bridge` 종료 코드 3, 표준 오류에 `비상정지가 끝나 브리지도 끕니다(코드 3)`, 가짜 브리지 프로세스가 남지 않음.
  - 브리지가 먼저 끝남 → 그 코드, 비상정지 프로세스가 남지 않음.
  - 신호(기존 `sigrun` 방식): 두 자식이 도는 중 TERM → 143, `estop.term`과 가짜 브리지 TERM 기록이 모두 있음, 두 프로세스 모두 남지 않음.
  - 끄기 지연: `FAKE_ESTOP_IGNORE_TERM=1`로 TERM → 약 10초 뒤 KILL 안내 줄, 브리지는 바로 끝나도 기다림이 10초를 넘지 않음(공통 기한).
  - `check_db` 대기 중 TERM(기존 시험 그대로) → `estop.log` 빔.
  - `check_db` 실패 → 비상정지를 부르지 않음(`estop.log` 빔).
  - `BD_IMAGE_PATHS`에 `pc/estop`이 있고, `pc/estop`만 바뀐 경우 `bd_git_rev`에 `+dirty`(기존 784행 근처 시험에 경우 추가).
  - `tool order …` → 비상정지를 부르지 않음.
  - 주소 값이 틀림 → 비상정지 · 브리지 모두 부르지 않고 1.
- [ ] **Step 2: 시험을 돌려 새 경우가 실패하는지 본다.** `bash docker/bridge/test_bridge_docker.sh` → 새 경우 FAIL.
- [ ] **Step 3: 구현.** Dockerfile은 `pc/service_bridge`와 같은 모양으로 세 곳에 더함. entrypoint `ep_run_bridge` 순서: `check_db`(+TEST) → `ep_check_estop_port` · `ep_estop_url_args` 검사(틀리면 exit 1) → `ep_wait_pair "$repo/install/estop/lib/estop/estop_node" --ros-args … -- python -m service_bridge.main --ros-args -p mode:=… -p comm_log_dir:=… <url 인자> <IPONIC_BRIDGE_ARGS>` → `exit $?`. `ep_wait_pair`는 각 자식을 `ep_wait_child`처럼 하위 셸에서 신호 처리를 되돌린 뒤 exec하고, 끝난 쪽이 비상정지면 안내 줄을 찍는다. 파일 머리 주석(인자 없음 줄)에 "비상정지 + 브리지"를 적는다. compose 환경 · 볼륨을 더하고 `IPONIC_BRIDGE_ARGS` 주석을 "(estop_url은 IPONIC_ESTOP_URL로 넘기면 됨)"으로.
- [ ] **Step 4: 시험 통과 확인.** `bash docker/bridge/test_bridge_docker.sh` → 실패 0.
- [ ] **Step 5: README.** `docker/bridge/README.md`에 비상정지가 같이 뜸, 새 환경 값 2개, 상태 파일 붙이기, "주행 관제를 먼저 끄고 브리지를 끔"을 적는다.
- [ ] **Step 6: 커밋.** `feat(bridge): 브리지 컨테이너가 비상정지 노드를 함께 띄움 (TT-185)`

### Task 2: 주행 관제 컨테이너에서 비상정지 빼기

**Files:**
- Modify: `bringup/iponic_bringup/launch/estop_it.launch.py`
- Modify: `pc/estop/test/test_launch_estop_it.py`
- Modify: `docker/fleet/entrypoint.sh` (`ep_fleet_args`)
- Modify: `docker/fleet/test_fleet_docker.sh`
- Modify: `docker/fleet/compose.yaml` (주석 2곳)
- Modify: `docker/fleet/README.md`

**Interfaces:**
- Produces: launch 인자 `with_estop`(기본 `"true"`, `DEFAULTS`에 추가). `build_actions(get)`은 `get("with_estop").lower() == "false"`이면 `[pc, *vision_includes(get)]`만 돌려줌(비상정지 Node · 이벤트 처리 없음).
- `ep_fleet_args` 첫 줄이 `with_estop:=false`.

- [ ] **Step 1: 시험을 먼저 쓴다.**
  - `test_launch_estop_it.py`: 시험 안 `DEFAULTS`에 `"with_estop": "true"`. 새 시험 `test_without_estop_has_no_estop_node`: `with_estop=false`로 `build_actions` → `Node`(package `estop`)가 없고 `IncludeLaunchDescription`이 있고 `RegisterEventHandler`가 없음. 새 시험 `test_with_estop_default_unchanged`: 기본값이면 지금과 같은 세 항목(Node · OnProcessStart · OnProcessExit→Shutdown).
  - `test_launch_estop_it.py`: `test_declares_with_estop_default_true` — `generate_launch_description()`의 `DeclareLaunchArgument` 중 `with_estop` 기본값이 `true`. 설치본이 없어 건너뛰면 통과로 세지 않는다(Step 4에서 `-rs`로 SKIP 0 확인).
  - `test_fleet_docker.sh`: 기존 `ep_fleet_args` 기대 출력 일곱 경우 맨 앞에 `with_estop:=false` 줄을 더한다. 506행 근처 인자 해석 시험은 개수만 보므로 허용값 `^[23]$`을 `^[34]$`로 바꾸고, 해석 결과 이름에 `with_estop`이 있는지도 확인.
- [ ] **Step 2: 실패 확인.** `bash docker/fleet/test_fleet_docker.sh`; launch 시험은 `cd ~/iponic_ws && colcon build --packages-select iponic_bringup estop && source install/setup.bash && python -m pytest /home/ane/dev_ws/roscamp-estop-bridge/pc/estop/test/test_launch_estop_it.py -q`(빌드 전 설치본 기준이라 새 시험 FAIL).
- [ ] **Step 3: 구현.** launch 머리 설명에 `with_estop` 한 단락("false: 브리지 컨테이너가 비상정지를 띄울 때, 설계 2026-12-28"). `ep_fleet_args`가 `printf 'with_estop:=false\n'`을 먼저 냄. 주행 관제 compose 주석에서 "비상정지 HTTP 포트(8100)"과 "estop_state.json"을 지움(붙이기는 ROS 로그 때문에 남김).
- [ ] **Step 4: 통과 확인.** 위 두 명령 → 실패 0, launch 시험은 `-rs`로 SKIP 0.
- [ ] **Step 5: README.** `docker/fleet/README.md`의 비상정지 관련 줄을 "비상정지는 브리지 컨테이너에서 뜸, 이 컨테이너는 `with_estop:=false`"로.
- [ ] **Step 6: 커밋.** `feat(fleet): 주행 관제 컨테이너는 비상정지 없이 launch (with_estop:=false, TT-185)`

### Task 3: 실행 창 망 판단에 "비상정지가 있어야 함" 인자

**Files:**
- Modify: `tools/run/fleet_launcher_core.py` (`network_verdict`)
- Test: `tools/run/test/test_fleet_launcher_core.py`

**Interfaces:**
- Produces: `network_verdict(nodes: set[str], services: set[str], c: Choice, estop_expected: bool = False) -> tuple[list[str], list[str]]`. `estop_expected=True`이면 `ALWAYS_NODES`의 `/estop`을 거절에 넣지 않음. 나머지 동작 그대로.

- [ ] **Step 1: 시험.** `test_network_verdict_estop_expected_skips_estop`: nodes `{"/estop"}`, 목업 선택 → `estop_expected=True`이면 거절 `[]`, 기본이면 `ALWAYS_NODES["/estop"]` 하나. `test_network_verdict_estop_expected_keeps_fleet`: `{"/fleet_manager", "/estop"}`, `True` → `/fleet_manager` 문구만.
- [ ] **Step 2: 실패 확인.** `python -m pytest tools/run/test/test_fleet_launcher_core.py -q` → TypeError로 FAIL.
- [ ] **Step 3: 구현.**
- [ ] **Step 4: 통과 확인.** 같은 명령 + `python -m pytest tools/run/test -q` 전체 통과.
- [ ] **Step 5: 커밋.** Task 4와 함께 커밋해도 됨(작아서). 따로 하면 `feat(run): 망 판단에 비상정지가 이미 있어야 하는 경우 (TT-185)`

### Task 4: 운영 화면 판단 (`ops_core`)

**Files:**
- Modify: `tools/ops/ops_core.py`
- Test: `tools/ops/test/test_ops_core.py` (`st()` 도우미에 새 칸 인자)

**Interfaces:**
- Produces (자료형, 모두 기본값을 둬서 기존 생성 코드가 깨지지 않게):
  - `BridgeState`에 `estop: bool | None = None`(브리지 컨테이너 자손에 `estop_node`가 있나, None = 못 읽음 · 컨테이너 없음), `estop_external: tuple[str, ...] = ()`(브리지 컨테이너 자손이 아닌 `estop_node`의 주인), `estop_url: str | None = None`(스냅샷 `estop_url`, None = 스냅샷 못 읽음), `arm_ship: dict | None = None`(스냅샷 `robots` 중 `robot_id == "arm_ship"` 줄, None = 줄 없음 · 못 읽음), `age_s: float | None = None`(컨테이너가 시작된 지 몇 초).
  - `OpsState.estop_port_busy` 주석을 "브리지가 꺼져 있을 때 8100"으로(값 뜻만 바뀜).
  - 상수 `ESTOP_EXTERNAL`, `ESTOP_SEEN`, `ESTOP_NOT_ON`, `ESTOP_NOT_READY`, `ESTOP_PORT_BAD`, `FLEET_STILL_ON`, `ESTOP_GONE`, `ESTOP_URL_EMPTY`, `ESTOP_URL_LOCAL`, `ESTOP_FAULT`(= `비상정지가 꺼져 있습니다(이상)`), `ESTOP_START_S = 30` — 문구는 Global Constraints 그대로.
  - `estop_port(env: Mapping[str, str]) -> int | None`: `IPONIC_ESTOP_PORT` 빈 값 → 8100, 1 ~ 65535 정수 → 그 값, 그 밖 → None.
  - `estop_readiness(b: BridgeState) -> str | None`: 브리지 RUNNING이 아니면 None. `work_state is None` → `확인 못 함`. `work_state["estop"]["active"]`가 bool → `준비됨`. 아니면(값 `null`) `estop is False` 또는 `age_s >= ESTOP_START_S` → `꺼짐`, 그 밖 → `준비 중`.
  - `estop_url_for(net: str, src: str | None, port: int) -> str | None`: local → `http://127.0.0.1:{port}/estop`, real · src 있음 → `http://{src}:{port}/estop`, real · src 없음 → None.
  - `route_src(text: str) -> str | None`: `ip route get` 출력에서 `src <IPv4>`의 주소.
  - `shell_has_estop_url(env: Mapping[str, str]) -> bool`: `"estop_url:=" in env.get("IPONIC_BRIDGE_ARGS", "")`.
  - `bridge_notes(s: OpsState) -> list[str]`: 순서대로 ① `estop_readiness(s.bridge) == "꺼짐"` → `ESTOP_FAULT` ② 브리지 꺼짐(STOPPED) · 주행 관제 컨테이너가 `_RUNNING_FLEET` → `ESTOP_GONE` ③ 브리지 켜짐 · `estop_url == ""` → `ESTOP_URL_EMPTY` ④ 브리지 켜짐 · `net == "real"` · 주소 호스트가 `127.0.0.1` 또는 `localhost` → `ESTOP_URL_LOCAL`. `estop_url is None`이면 ③ ④를 내지 않음.
  - `stand_text(s: OpsState) -> str | None`: 주행 관제가 `_RUNNING_FLEET`이고 `s.fleet.rl == "real"`일 때만 글. `work_state is None` 또는 `arm_ship is None` → `세우기 노드 상태 모름`; `arm_ship.get("fault") == "COMM_LOST"` → `세우기 노드 연결 안 됨`; 그 밖 → `세우기 노드 연결됨({fsm_state})`.
  - `state_json`: `"bridge"`에 `"notes": bridge_notes(s)`, `"estop_ready": estop_readiness(s.bridge)`, `"fleet"`에 `"stand": stand_text(s)`를 더함(`arm_ship` · `age_s`는 그대로 따라감, 화면은 쓰지 않음).
- 검사 바뀜:
  - `_bridge_start`: 기존 검사 뒤에 `estop_external`이 있으면 `ESTOP_EXTERNAL.format(where=…)`(호스트 브리지와 같은 꼴로 바로 돌려줌), `estop_port(env)`가 None이면 포트 값 거절 문구, `estop_port_busy` None/True면 `비상정지 포트 {port}을 확인하지 못했습니다` / `…다른 프로그램이 쓰고 있습니다`(주행 관제에서 옮김, `port`는 `estop_port(env)`).
  - `_bridge_stop`: 기존 검사 뒤 `_run_block` 앞에, 주행 관제 상태가 `Health.UNKNOWN.value`이면 `주행 관제 상태를 확인하지 못해 브리지를 끄지 않습니다`, `_fleet_on(s.fleet)`이면 `FLEET_STILL_ON`.
  - `_fleet_start`: 비상정지 포트 검사를 지우고, `estop_readiness(s.bridge)`가 None(브리지 꺼짐) · `꺼짐` → `ESTOP_NOT_ON`, `준비 중` · `확인 못 함` → `ESTOP_NOT_READY`.
  - 브리지 끄기 확인 문구(`NO_ANSWER_STOP`와, 응답이 있을 때 화면 확인창 문구 — Task 6)에 `비상정지도 함께 꺼집니다`를 더함.

- [ ] **Step 1: 시험을 먼저 쓴다.** 이름과 기대값:
  - `test_estop_url_for_local` → `http://127.0.0.1:8100/estop`; `test_estop_url_for_real` (`"192.168.2.19"`, 8101) → `http://192.168.2.19:8101/estop`; `test_estop_url_for_real_no_src` → None.
  - `test_route_src` (`"192.168.2.19 dev wlp2s0 src 192.168.2.10 uid 1000 \n    cache"`) → `"192.168.2.10"`; 빈 글 → None.
  - `test_shell_has_estop_url`.
  - `test_bridge_start_blocked_by_host_estop` (`estop_external=("fleet-run",)`) → `["호스트에서 띄운 비상정지가 돌고 있습니다(fleet-run). 그 세션을 먼저 끄세요"]`.
  - `test_bridge_start_estop_port_busy` / `_unknown`.
  - `test_bridge_stop_blocked_when_fleet_on` (`fleet_status="켜짐"`, 브리지 켜짐) → `[FLEET_STILL_ON]`; `"켜는 중"`도 같음; `test_bridge_stop_blocked_when_fleet_unknown`; `test_bridge_stop_ok_when_fleet_off`.
  - `test_estop_port`: 빈 값 8100, `"8101"` 8101, `"0"` · `"abc"` · `"70000"` None. `test_bridge_start_bad_estop_port`.
  - `test_bridge_start_estop_port_8101`: env `IPONIC_ESTOP_PORT=8101`, `estop_port_busy=True` → 문구에 `8101`(점유 검사 값은 Task 5가 8101로 읽은 것).
  - `test_estop_readiness_*`: 꺼짐(None), 스냅샷 없음(`확인 못 함`), `active` true · false(`준비됨`), `null` · age 10(`준비 중`), `null` · age 31(`꺼짐`), `null` · `estop=False`(`꺼짐`).
  - `test_fleet_start_needs_bridge_estop`: 브리지 꺼짐 → `ESTOP_NOT_ON`; 준비 중 → `ESTOP_NOT_READY`; 준비됨 → 둘 다 없음. 기존 비상정지 포트 시험 두 개는 브리지 켜기로 옮긴다.
  - 기존 시험 보완(검토 5): `st()` 기본은 브리지 꺼짐이므로, 주행 관제 켜기가 통과 · 확인창 · 망 검사까지 가야 하는 기존 시험(`test_ops_core.py` 490행 근처, `test_ops_web.py`의 `state()`)에는 같은 망의 브리지 켜짐 + `work_state={"estop": {"active": False}, ...}`을 명시한다. 거절 시험은 의도한 문구로 막혔는지 문구까지 비교한다.
  - `test_bridge_notes_*`: ①(age 31 → 있음, age 10 → 없음) ② ③(`""` → 있음, `None` → 없음) ④(`real` · `http://localhost:8100/estop` → 있음, `local` → 없음).
  - `test_stand_text_*`: 주행 관제 꺼짐 → None; `rl="mock"` → None; `work_state=None` → 모름; `arm_ship=None` → 모름; `{"fault": "COMM_LOST", "fsm_state": "IDLE"}` → 연결 안 됨; `{"fault": "", "fsm_state": "BUSY"}` → `세우기 노드 연결됨(BUSY)`.
  - `test_state_json_has_bridge_notes_and_stand`.
- [ ] **Step 2: 실패 확인.** `python -m pytest tools/ops/test/test_ops_core.py -q` → 새 시험 FAIL.
- [ ] **Step 3: 구현.** (Task 3의 `network_verdict` 인자는 Task 5가 씀.)
- [ ] **Step 4: 통과 확인.** `python -m pytest tools/ops/test/test_ops_core.py tools/ops/test/test_ops_web.py -q` → 통과(`test_ops_web`의 비상정지 포트 관련 기대가 있으면 함께 고침).
- [ ] **Step 5: 커밋.** `feat(ops): 비상정지 검사 · 알림을 브리지 기준으로, 세우기 노드 표시 판단 (TT-185)`

### Task 5: 운영 화면 상태 읽기 · 실행 (`ops_sys`, `ops_web`)

**Files:**
- Modify: `tools/ops/ops_sys.py`
- Modify: `tools/ops/ops_web.py` (망 검사 대상에 브리지 real 켜기)
- Test: `tools/ops/test/test_ops_sys.py`, `tools/ops/test/test_ops_web.py`

**Interfaces:**
- Consumes: Task 4의 `BridgeState` 새 칸 · `estop_url_for` · `route_src` · `shell_has_estop_url` · `ESTOP_SEEN`; Task 3의 `network_verdict(..., estop_expected=True)`.
- Produces:
  - `_bridge`는 `self._inspect(BRIDGE_CONTAINER)`로 읽음(상태 · PID · 시작 시각 · 환경). 읽지 못함 = UNKNOWN, `_Box(None)` = STOPPED로 지금 판단을 유지. 켜져 있으면 `mine = descendants([box.pid], procs)`, `estop = any(is_exe(p.argv, ESTOP_EXE) for p in procs if p.pid in mine)`, `age_s = clock - started`. `estop_external = self._outside((ESTOP_EXE,), mine, procs, panes)`(꺼져 있으면 `mine = set()`). 스냅샷에서 `estop_url`(글이 아니면 None)과 `robots`의 `arm_ship` 줄을 꺼냄.
  - `_estop_port_busy(bridge: BridgeState)`: 브리지가 RUNNING이면 False, 아니면 포트 검사.
  - `_fleet`: 외부 판단 `exes = (FLEET_EXE,)`(R-2), `Observation(True, fleet_seen, True, age)`(R-3).
  - `_command_env(self, a, env)`(정적 메서드 → 메서드): 브리지 켜기면 먼저 복사본에서 `IPONIC_ESTOP_URL`을 지운다. `shell_has_estop_url(env)`가 거짓이면 자동 계산 값을 넣는다. real: `a.server`의 호스트(`rsplit(":", 1)[0]`, 비면 계산 안 함)로 `self._read(["ip", "route", "get", host])` → `route_src` → `estop_url_for(…, estop_port(env))`. 값이 None이면 넣지 않음. 예외를 내지 않음.
  - `read_state(env)`의 `_estop_port_busy(bridge, port)`는 `estop_port(env)`로 검사(None이면 검사하지 않고 None).
  - `network_blockers`: 대상에 `bridge`(real 켜기) 추가 → 망 검사 결과 `"/estop" in seen`이면 `[ESTOP_SEEN]`, 아니면 `[]`. 주행 관제는 `network_verdict(seen, seen_services, choice, estop_expected=True)`.
  - `ops_web.py` 210행 조건을 `a.target in ("bridge", "fleet", "central")`로.

- [ ] **Step 1: 시험을 먼저 쓴다** (`make(tmp_path, overrides, tree, http, exec_answers)` 방식, `BASE`의 브리지 inspect 답을 `INSPECT_FMT` 꼴로 바꿈):
  - `test_bridge_estop_seen_in_container`: 브리지 init PID 아래 `estop_node` → `estop is True`, `estop_external == ()`.
  - `test_bridge_estop_missing`: 아래에 없음 → `estop is False`, `age_s` 계산.
  - `test_bridge_host_estop_is_external`: tmux 세션 아래 `estop_node` → `estop_external == ("<세션>",)`; 브리지 꺼짐에서도 같음.
  - `test_bridge_snapshot_estop_url_and_arm_ship`: `Http({"work_state": {...}, "estop_url": "", "robots": [{"robot_id": "arm_ship", "fault": "COMM_LOST", "fsm_state": "IDLE"}]})` → `estop_url == ""`, `arm_ship["fault"] == "COMM_LOST"`; 스냅샷 None → 둘 다 None.
  - `test_estop_port_busy_checked_when_bridge_off` / `_false_when_bridge_on`.
  - `test_fleet_on_without_estop_in_container`: 주행 관제 컨테이너 아래 `fleet_manager_node`만 → 상태 `켜짐`.
  - `test_fleet_external_ignores_bridge_estop`: 브리지 컨테이너 아래 `estop_node`, 주행 관제 꺼짐 → 주행 관제 `꺼짐`(외부 실행 아님).
  - `test_bridge_start_env_real_estop_url`: `ip route get 192.168.2.19` 답 `"192.168.2.19 dev x src 192.168.2.10 uid 1000"` → `run_action` 실행 env의 `IPONIC_ESTOP_URL == "http://192.168.2.10:8100/estop"`.
  - `test_bridge_start_env_local_estop_url` → `http://127.0.0.1:8100/estop`.
  - `test_bridge_start_env_shell_url_wins`: env에 `IPONIC_BRIDGE_ARGS="-p estop_url:=http://a/estop"` → `IPONIC_ESTOP_URL` 없음, `ip` 명령도 부르지 않음.
  - `test_bridge_start_env_route_fails`: env에 옛 `IPONIC_ESTOP_URL=http://old:8100/estop`, `ip` 답 rc 2 → 실행 env에 `IPONIC_ESTOP_URL` 없음, 실행은 함.
  - `test_bridge_start_env_empty_server`: real · 서버 칸 빔 → `ip`를 부르지 않고 주소 없음.
  - `test_bridge_start_env_shell_url_dropped`: 셸 `IPONIC_ESTOP_URL`만 있고 경로 조회 성공 → 자동 계산 값으로 바뀜.
  - `test_estop_port_busy_uses_shell_port`: env `IPONIC_ESTOP_PORT=8101`, 8100만 점유 → False, 8101만 점유 → True.
  - `test_bridge_start_env_estop_port_from_shell`: env `IPONIC_ESTOP_PORT=8101` → `:8101/estop`.
  - `test_network_blockers_bridge_real_estop_seen` → `[ESTOP_SEEN]`; `_not_seen` → `[]`; `test_network_blockers_fleet_allows_estop`: 망에 `/estop`만 → 주행 관제 켜기 거절 없음.
  - `test_ops_web`: 브리지 real 켜기 요청이 망 검사를 부르는지(기존 주행 관제 시험과 같은 꼴).
- [ ] **Step 2: 실패 확인.** `python -m pytest tools/ops/test -q`.
- [ ] **Step 3: 구현.**
- [ ] **Step 4: 통과 확인.** `python -m pytest tools/ops/test tools/run/test -q` → 통과. ROS 없는 수집: `env -i PATH=/usr/bin:/bin HOME=$HOME /usr/bin/python3 -m pytest tools/ops/test tools/run/test -q` → 통과.
- [ ] **Step 5: 커밋.** `feat(ops): 브리지 컨테이너의 비상정지 읽기 · 비상정지 주소 자동 전달 (TT-185)`

### Task 6: 화면 표시와 안내 문서

**Files:**
- Modify: `tools/ops/static/ops.js` (`render`, 브리지 끄기 확인 문구)
- Modify: `tools/ops/static/index.html` (필요하면 알림 자리)
- Modify: `docs/운영_화면_사용_안내.md` (51 · 55 · 117 · 268 · 271 · 396 · 433행 근처), `tools/ops/README.md` (40 · 109행, 검사 목록)
- Modify: `docs/superpowers/specs/2026-12-22-lan-container-operations-design.md` (3-3 · R-8 · 6장 4번), `docs/superpowers/specs/2026-12-23-fleet-container-ops-design.md` (비상정지 줄), `docs/RL_운영_실행_안내.md`, `docs/설계/설계_검토_사항.md` (Q-30 덧붙임)

**Interfaces:**
- Consumes: `state_json`의 `bridge.notes: list[str]`, `bridge.estop: bool | null`, `fleet.stand: string | null`.

- [ ] **Step 1: 화면.** 브리지 칸 상세에 `["비상정지", b.estop_ready]`(`준비됨` · `준비 중` · `꺼짐` · `확인 못 함`, 브리지 꺼짐이면 null); `b.notes`를 칸 아래 알림 줄로(기존 주행 관제 `warn` 자리와 같은 모양), `ESTOP_FAULT`가 있으면 카드에 나쁨 색(R-1). 주행 관제 칸 상세에 `["세우기 노드", f.stand]`. 주행 관제 칸의 "주행 관제가 꺼져 있는 동안 비상정지 장치도 꺼져…" 글은 브리지 칸으로 옮겨 "브리지가 꺼져 있는 동안…"으로(브리지 꺼짐일 때 보임). 브리지 끄기 확인 문구 끝에 `비상정지도 함께 꺼집니다`.
- [ ] **Step 2: 화면 확인.** 운영 화면을 시험 포트로 띄워(실제 컨테이너 없이도 상태 읽기는 됨) Playwright로 브리지 · 주행 관제 칸을 찍어 본다. 가짜 상태가 필요하면 `test_ops_web`의 가짜 probe로 띄우는 방법을 쓴다.
- [ ] **Step 3: 문서.** 설계 6장 표대로 고친다. `운영_화면_사용_안내.md`에는 `IPONIC_BRIDGE_ARGS` 손 설정 "필요 없음(다른 주소를 쓸 때만)", 켜는 순서 "브리지를 켜면 비상정지도 켜짐", 끄는 순서 "주행 관제를 먼저 끔(터미널 `bridge_docker.sh down`은 이 순서를 검사하지 않음)", 옮기는 날 두 이미지를 함께 다시 빌드. 117행의 "주행 관제가 꺼져 있으면 비상정지 장치도 꺼진 것" 줄을 브리지 기준으로, 268행 근처 대체 `curl`은 실제 포트(`<IPONIC_ESTOP_PORT, 기본 8100>`)로, 433행 표의 `pc/estop`을 "서비스 브리지" 줄로 옮김.
- [ ] **Step 4: 전체 시험.** `python -m pytest tools/ops/test tools/run/test -q`, `bash docker/bridge/test_bridge_docker.sh`, `bash docker/fleet/test_fleet_docker.sh`, `bash tools/ops/test/test_pode_connect.sh`, `ruff check tools/ops tools/run bringup/iponic_bringup/launch`.
- [ ] **Step 5: 커밋.** `feat(ops): 브리지 칸에 비상정지 · 알림, 주행 관제 칸에 세우기 노드, 안내 문서 (TT-185)`

### Task 7: 이미지 빌드와 손 시험 (사용자와 함께)

운영 PC 이미지를 바꾸는 일이라 사용자 확인 뒤에 한다. 시험 worktree(`roscamp-rl-1225`)와 포트가 겹치지 않게 운영 포트(8000 · 8100 · 50001)로 한다.

- [ ] **Step 1:** 사용자 승인 뒤 `iponic/bridge:dev` · `iponic/fleet:dev`를 이 브랜치로 함께 빌드.
- [ ] **Step 2:** 설계 7장 손 시험 1 ~ 5를 돌리고 결과를 PR 본문에 적는다. 검토 5 보완:
  - 첫 POST로 정지 상태를 만든 뒤, 주행 관제를 다시 켜는 동안은 상태를 바꾸지 않는 요청(`curl -s http://<관제 PC>:<포트>/estop`)으로만 응답을 확인하고, 다시 켜기 전후 같은 정지 상태가 유지되는지 본다.
  - 비상정지 프로세스 죽이기 시험은 장치가 실제로 정지한 것을 확인한 뒤 한다. 브리지를 다시 켠 뒤 저장된 정지 상태가 돌아오는지 확인한다.
- [ ] **Step 3:** PR은 사용자가 요청할 때 올린다(기준 `dev`, `ci-ros` 라벨 없음, 본문에 로컬 ROS 시험 결과, 박정욱 님 리뷰 요청: `estop_it.launch.py` · `docker/fleet/entrypoint.sh`).

---

## 검토 의견 · TT-185

`feat/estop-in-bridge`의 `40f597e6` 기준으로 설계 v0.3과 기존 코드를 대조했다. 구현 전에 아래 1~3번을 계획에 반영하는 것이 좋다. 4~6번은 시험과 운영 안내에 보완할 내용이다. 컨테이너와 실물 장치는 실행하지 않았다.

### 1. 높음 · Task 1에서 실제 비상정지 노드까지 종료 신호가 닿도록 한다

`ros2 run`은 실제 노드를 자식으로 띄우고 기다린다. 이 PC의 Jazzy `ros2run/api/__init__.py` 64~70행은 `subprocess.Popen`으로 노드를 실행하며, TERM을 자식에게 전달하는 처리가 없다. 따라서 `ep_wait_pair`가 직접 자식 PID에만 TERM을 보내면 `ros2 run`이 먼저 끝나고 `estop_node`는 정리할 기회를 잃을 수 있다. 가짜 `ros2` 하나의 신호 기록으로는 이 경우를 잡기 어렵다.

비상정지 명령을 별도 프로세스 그룹으로 띄워 그룹에 신호를 보내거나 실제 노드를 직접 실행하는 방식을 정한다. 두 자식에 먼저 신호를 보내고 **공통 10초** 안에 정리한 뒤 남은 프로세스만 강제 종료한다. 가짜 `ros2`가 자식 노드를 띄우는 시험에서 노드의 TERM 수신과 종료를 확인한다. 브리지 선종료, 외부 TERM, 종료 지연을 각각 검증하고, `check_db` 대기 중 TERM도 Task 1의 시험 목록에 넣는다.

### 2. 높음 · Task 4~5의 포트 검사와 실제 기동 포트를 일치시킨다

Task 5는 주소와 기동에 `IPONIC_ESTOP_PORT`를 쓰지만 Task 4의 점유 검사와 안내 문구는 8100으로 고정돼 있다. 8101을 쓰는 경우 8100만 점유돼도 켜기를 막고, 8101만 점유된 경우에는 검사를 통과한 뒤 비상정지 노드가 포트를 열지 못해 브리지까지 종료될 수 있다.

운영 화면이 읽은 유효 포트를 점유 검사, 거절 문구, 자동 주소에 공통으로 쓴다. 빈 값은 8100으로 처리하고 잘못된 값은 켜기 전에 이유를 표시한다. 8101 설정에서 8100만 점유된 경우와 8101만 점유된 경우를 각각 시험한다. Task 6의 비상정지 대체 `curl` 안내에도 실제 포트를 쓰도록 명시한다.

근거 [운영 화면 포트 검사](../../../tools/ops/ops_sys.py#L335) · [비상정지 HTTP 기동](../../../pc/estop/estop/estop_node.py#L50) · [대체 정지 명령](../../운영_화면_사용_안내.md#L268)

### 3. 높음 · Task 4~6에서 프로세스 발견과 비상정지 준비를 구분한다

R-4를 유지해도 `estop_node` 프로세스는 HTTP 서버가 열리기 전에 보일 수 있다. 또 `check_db` 대기 중에는 비상정지가 아직 뜨지 않는데, Task 6은 브리지 컨테이너가 실행 중이면 기존 경고를 숨긴다. 이때 상세에는 ‘꺼짐’만 보이고, 30초가 지나기 전에는 [비상정지]를 쓸 수 없다는 안내가 없다.

브리지 기동 중과 상태 확인 불가에도 비상정지 사용 가능 여부를 분명히 표시한다. 주행 관제 켜기 판단에서 프로세스 발견만으로 허용할지, 기존 스냅샷의 `work_state.estop.active`가 알려질 때까지 기다릴지 설계에 명시한다. 후자를 택하면 `true`와 `false`는 모두 신호 수신으로 처리하고 `null`은 미확인으로 둔다. HTTP 동작은 별도로 Task 7에서 확인한다.

근거 [노드 기동 순서](../../../pc/estop/estop/estop_node.py#L44) · [정지 상태 표현](../../../pc/service_bridge/service_bridge/core/estop.py#L16) · [운영 화면 표시](../../../tools/ops/static/ops.js#L336)

### 4. 보통 · Task 5의 주소 우선순위와 실패 시 동작을 확정한다

기존 `_command_env`는 셸 환경을 복사한다. 자동 계산이 실패해 값을 새로 넣지 않아도 셸에 남은 `IPONIC_ESTOP_URL`이 compose로 넘어갈 수 있다. 이 경우 빈 주소 알림 대신 예전 주소가 쓰인다. `IPONIC_BRIDGE_ARGS`의 명시적 주소, 셸의 `IPONIC_ESTOP_URL`, 자동 계산 사이의 우선순위를 정한다. 자동 계산 실패 시 빈 주소를 보장하려면 복사본에서 기존 값을 제거한다. 기존 값이 있는 상태에서 경로 조회 실패, 서버 칸이 빈 경우, 잘못된 포트 입력을 시험한다.

근거 [환경 복사와 망 검사](../../../tools/ops/ops_sys.py#L524) · [호스트 실행 창의 주소 설정](../../../tools/run/tmuxp_1cha_real.yaml#L15)

### 5. 보통 · 기존 시험의 전제와 새 기동 순서를 함께 고친다

- Task 2의 셸 시험 506행은 launch에 선언된 이름을 확인하지 않고 인자 해석 결과의 개수만 검사한다. 기존 허용값 2·3을 새 인자 수에 맞춰 바꾸고, Python 시험에서 `generate_launch_description()`이 `with_estop`을 기본값 `true`로 선언하는지도 확인한다. 설치본이 없어 건너뛴 경우는 통과로 세지 않는다. [셸 시험](../../../docker/fleet/test_fleet_docker.sh#L502) · [launch 시험](../../../pc/estop/test/test_launch_estop_it.py#L53)
- Task 4의 `st()`와 웹 시험의 `state()`는 기본값이 브리지 꺼짐이다. 주행 관제 켜기 성공·확인창·망 검사 시험에는 같은 망의 브리지와 비상정지가 켜진 상태를 명시한다. 기존 포트 점유를 이용한 거절 시험도 새 조건으로 바꿔야 의도한 이유로 막혔는지 확인할 수 있다. [판단 시험](../../../tools/ops/test/test_ops_core.py#L490) · [웹 시험](../../../tools/ops/test/test_ops_web.py#L36)
- Task 7의 첫 POST는 정지 상태를 남긴다. 이후 주행 관제 재기동 중에는 상태를 바꾸지 않는 요청으로 HTTP 응답을 확인하고, 재기동 전후 같은 정지 상태가 유지되는지 확인한다. 비상정지 프로세스 종료 시험은 장치의 실제 정지를 확인한 뒤 진행하고, 브리지 재기동 후 저장된 정지 상태도 확인한다. [상태 저장과 복원](../../../pc/estop/estop/state.py#L146)

### 6. 낮음 · 이미지 출처와 운영 안내를 맞춘다

R-5의 환경 전달은 기존 방식으로 가능하다. 다만 `tools/run/bridge_docker.sh`의 `BD_IMAGE_PATHS`에 `pc/estop`이 없어 해당 코드만 수정한 이미지에는 `+dirty`가 빠진다. Task 1에 경로 추가와 기존 `bd_git_rev` 시험 보완을 넣는다. Task 6에서는 운영 안내 117행의 옛 경고와 433행의 이미지별 입력 목록도 함께 수정한다.

근거 [이미지 입력 목록](../../../tools/run/bridge_docker.sh#L25) · [커밋 표시 시험](../../../docker/bridge/test_bridge_docker.sh#L784) · [운영 안내](../../운영_화면_사용_안내.md#L433)

## 검토 반영 (12-28)

| 번호 | 반영 |
|---|---|
| 1 | 비상정지 실행 파일을 바로 띄움(`ros2 run` 안 씀), 끄기 신호 공통 10초, 가짜 노드의 TERM 수신 · 끄기 지연 · `check_db` 대기 중 TERM 시험(Task 1). 설계 3-2 v0.4 |
| 2 | `estop_port(env)` 하나로 점유 검사 · 거절 문구 · 주소, 잘못된 값 거절, 8100만 · 8101만 점유 시험, 대체 `curl` 포트(Task 4 · 5 · 6). 설계 4-1 v0.4 |
| 3 | 사용자 결정: 주행 관제 켜기는 브리지가 비상정지 값을 받은 뒤(`work_state.estop.active`가 bool). `estop_readiness` 네 상태와 `준비 중` 거절 · 표시(Task 4 · 6). 설계 5-1 · 5-2 v0.4 |
| 4 | 사용자 결정: 셸에 남은 `IPONIC_ESTOP_URL`은 지우고, `IPONIC_BRIDGE_ARGS` > 자동 계산. 옛 값 + 경로 조회 실패 · 서버 칸 빔 시험(Task 5). 설계 2-2 · 4-1 v0.4 |
| 5 | launch 인자 해석 허용값 · `with_estop` 선언 시험, SKIP을 통과로 세지 않음(Task 2), 기존 주행 관제 켜기 시험에 브리지 · 비상정지 준비 명시(Task 4), 손 시험 순서(Task 7) |
| 6 | `BD_IMAGE_PATHS`에 `pc/estop` · `+dirty` 시험(Task 1), 안내 117 · 433행(Task 6) |
