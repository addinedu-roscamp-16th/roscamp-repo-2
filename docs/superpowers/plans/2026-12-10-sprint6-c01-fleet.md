# C-01 ③ fleet 노드 재시작 복구 (RQ-F1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** fleet 노드가 켜질 때 배정을 닫고, `Hello` 뒤 `/bridge/list_open_trips`를 재시도 규칙대로 불러 판정용 주문판과 함께 주문 코어에 되살리기 입력을 넣고, 바구니 확인 대기 Pode를 표시한 뒤 배정을 연다. [다시 투입]은 격리 Pode와 확인 대기 Pode의 길을 나눈다.

**Architecture:** 목록 부르기 상태(요청 번호 · 간격 · 판정용 주문판 · 대기 로그)는 ROS 없는 새 모듈 `fleet_manager/open_trips.py`의 `ListCaller`가 맡고, 노드는 보내고 답을 넣기만 한다(`report_queue`와 같은 꼴). 확인 대기 표시는 교통 층 로봇 칸 `basket_check`이고 `calls.py` `eligible`에서만 쓴다. 표시 켜기는 기록되는 새 입력 `FleetManager.set_basket_check`, 끄기는 `FleetManager.reinstate` 안의 확인 대기 길이 한다.

**Tech Stack:** Python 3.12, rclpy (ROS 2 Jazzy), pytest

**Spec:** `docs/superpowers/specs/2026-12-10-sprint6-c01-recovery-design.md` (4판, 5-5 전체 · 4-3 · 7장 PR 3). 근거: `reports/스프린트_6회차/개발요청_fleet_시험모드_재시작복구_2026-12-07_AI용.md` RQ-F1 1 ~ 8단계 · 로그 줄, 6장 F-1 · F-10 · F-11, 0장 F-18 판정 세부.

**선행 (이 계획을 시작하기 전에):**
- PR 3 시작 전: fleet 개발 요청 16판 초안(설계 6장, "상황 | 제안"), `calls.py` 병합 순서 협의(박정욱 님 `feat/s7-dock-front`가 179행 근처를 고침. 이 계획은 `_robot_info` `eligible`(지금 151행 근처)을 고침).
- ① 브랜치(`feat/sprint6-c01-bridge`)의 `BASKET_CHECK` 커밋(contract 1.8 `robot_status: [BASKET_CHECK]`). 이 계획은 문자열 `"BASKET_CHECK"`만 쓴다.
- C-09a(`feat/sprint6-c09a-report-event`)가 먼저 병합됨. `fleet_manager_node.py`의 `EVENT` 클라이언트 · `_queue_event`, `report_queue.py`의 `EVENT` 종류, `adapters.py`의 `report_event_*`, `EventOut.trip_id` 위에 얹는다.
- PR 1(`feat/sprint6-c01-core`) 병합 또는 그 위에서 시작.

**브랜치:** `feat/sprint6-c01-fleet` (PR 1 브랜치 위). 다음 PR 4 `feat/sprint6-c01-mode-reset`이 이 위에 온다.

## Global Constraints

- contract · `.srv` · `.msg`를 바꾸지 않는다. 새 이름(사건 코드 · 사유 값)을 만들지 않는다. `fault_reason` 값 `"BASKET_CHECK"`와 기존 거절 코드(`NOT_READY` · `NOT_STOPPED` · `ORDER_STATE` · `UNKNOWN_TARGET` · `LOCK_RELEASED`)만 쓴다.
- 주문 코어에 닿는 모든 새 입력은 `FleetManager` 공개 메서드의 `_input`으로 기록 · 재생된다(`tools/replay.py`). 노드가 `core.orchestrator` · `core.traffic`을 직접 바꾸지 않는다.
- 켜질 때 gate는 `{"mode", "recovery"}` (이름 값 `GATE_MODE = "mode"`, 새 `GATE_RECOVERY = "recovery"`). `recovery`는 `recover_trips`와 확인 대기 표시를 넣은 뒤에만 지운다.
- 목록 재시도: 3초(`REPORT_REPLY_LIMIT_S`) 안에 답이 없거나 `accepted=false`면 `params.report_retry_s`(1초)부터 두 배씩, 상한 `params.report_retry_max_s`(10초), 간격에 `goal_tracker._factor`(±20%, `RETRY_JITTER`)를 곱한다. 난수는 생성자로 주입. 다시 보낸 뒤 온 옛 답은 요청 번호로 버린다. **자동 `Hello`는 하지 않는다**(F-11).
- 로그: `reason == "INVALID_REQUEST"`는 ERROR(보낸 epoch만 적음), 그 밖의 실패(`DB_ERROR` · 답 없음 · 시간 넘김)는 INFO. 복구 중 5초마다 INFO `RECOVERY_WAIT list` 또는 `RECOVERY_WAIT board`. 이 로그들은 `EventOut`으로 내지 않는다(C-09a가 WARN 이상 사건을 모두 브리지 알림으로 보내므로 알림 홍수가 남).
- 판정용 주문판(F-1): 요청을 보내는 순간 가진 가장 최근 주문판의 `order_id` 집합을 그 요청 번호에 묶는다. 주문판을 한 번도 못 받았으면 보내지 않는다.
- 확인 대기(F-18): 되살린 `HELD` 건의 `robot_id` Pode, 그리고 첫 위치가 대기 · 충전 자리(`site.parking`) 밖이거나 위치가 없는 모든 운반 Pode. "자리 안" = 그 위치에서 가장 가까운 지도 노드가 `site.parking`에 있고 그 거리 ≤ `params.arrival_tolerance_m`(0.15). "첫 위치" = 노드가 켜진 뒤 받은 `RobotState` 중 `state != "LOCALIZING"`인 첫 보고의 위치. 청소 로봇은 대상 아님.
- 확인 대기는 `fault`를 건드리지 않고 `fault_reason`만 `"BASKET_CHECK"`. 고장 · 통신 사유가 있으면 그것이 먼저 보인다. 관리자 알림(사건)으로 띄우지 않는다.
- 파일 담당: `fleet_manager_node.py` · `adapters.py` · `manager.py` · 교통 층(`traffic/api.py` · `traffic/zone/*.py`)은 박정욱 님 PR 리뷰. `open_trips.py`(새 파일) · `board_trips_stub.py`는 주문·운영 관제 파일.
- 문서 · 주석 · 커밋 메시지는 한국어. 새 사람 이름을 적지 않는다.
- 커밋: 파일을 경로로 하나씩 `git add`(`-A` · `.` 금지), bare `git stash` 금지, push · PR 금지. 커밋마다 먼저 따로 한 명령으로 `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark`(훅이 decision-scout를 요청하면 돌리고 `[사용자 결정 필요]`가 있으면 멈춰 보고). 메시지 끝 줄 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- DB 비밀번호 파일(`~/.pgpass`, `design/db/secrets/` 등)은 열지 않는다.
- 시험 명령(worktree 뿌리에서):
  - fleet_core(`FC`): `cd pc/fleet_core && python3 -m pytest -q -p no:cacheprovider <파일>`
  - fleet_manager(`FM`): `source /opt/ros/jazzy/setup.bash && source /home/ane/dev_ws/roscamp-repo-2/install/setup.bash && export ROS_DOMAIN_ID=77 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST && cd pc/fleet_manager && PYTHONPATH=$PWD/../fleet_core:$PWD/../service_bridge:$PWD:$PYTHONPATH python3 -m pytest -q -p no:cacheprovider <파일>`
  - 브리지(`SB`, 대역 시험만): `source /opt/ros/jazzy/setup.bash && source /home/ane/dev_ws/roscamp-repo-2/install/setup.bash && PYTHONPATH=$PWD/pc/fleet_core:$PYTHONPATH IFP_PG_DSN=service=ifp_test_admin ~/venv/iponic/bin/python -m pytest pc/service_bridge/test -q -p no:cacheprovider` (전부 약 4분). `pc/fleet_core/test`와 같은 실행에 넣지 않는다.

## Review Focus

1. **기존 노드 시험 · 가짜 시나리오가 복구에서 멈춤**: 켜질 때 `recovery`가 닫히므로 목록 서버가 없거나 빈 목록만 주면 주문판의 주문이 모두 "끝난 건"(F-1)이 되어 배정이 0이 된다. 가짜 central + 대역(`tools/sim/run_scenarios.sh`, `pc.launch.py bridge_stub`)은 `--trips` 없이 뜬다 → 대역이 파일이 없을 때 본 주문판을 `RECEIVED` 목록으로 돌려준다(Task 6 `test_open_list_mirrors_the_board_without_files`), 노드 시험 `World`도 같게(Task 5 `test_an_order_goes_through_fill_and_swap_to_its_report` 그대로 통과).
2. **주문판보다 먼저 보낸 요청의 답**: 주문판이 오기 전에는 보내지 않고, 재시도 요청마다 그때의 최신 주문판을 묶는다 → Task 3 `test_no_request_before_a_board_and_each_request_takes_the_board_it_was_sent_with`.
3. **3초 넘겨 버린 요청의 늦은 답이 다음 요청 뒤에 옴**: 옛 번호는 버리고 되살리기 입력이 한 번만 들어간다 → Task 3 `test_a_late_answer_to_an_old_request_is_dropped`, Task 5 `test_recovery_input_goes_in_once`.
4. **확인 대기 Pode가 움직이는 중에 [다시 투입]**: 거절(`NOT_STOPPED`)하고 표시 유지. 되살린 보류가 남았으면 격리 길이든 확인 대기 길이든 `ORDER_STATE` → Task 2 `test_a_moving_pode_is_refused_not_stopped`, `test_reinstate_waits_until_the_revived_hold_is_done_on_both_paths`.
5. **확인 대기 Pode가 고장(ERROR)으로 바뀜**: `fault_reason`은 고장 사유, [다시 투입]은 지금 규칙(먼저 치우기)대로 거절, 치운 뒤 격리 길로 들어가면 새 로봇 객체라 표시도 사라짐 → Task 1 `test_a_fault_hides_the_basket_check_reason`, Task 2 `test_an_isolated_pode_goes_the_old_way_and_loses_the_mark`.

---

## 파일 구조

| 파일 | 할 일 | 담당 |
|---|---|---|
| `pc/fleet_core/fleet_core/traffic/zone/robots.py` | 로봇 칸 `basket_check` | 박정욱 님 리뷰 |
| `pc/fleet_core/fleet_core/traffic/zone/calls.py` | `set_basket_check`, `eligible`에 `not m.basket_check` | 박정욱 님 리뷰 |
| `pc/fleet_core/fleet_core/traffic/zone/health.py` | `basket_check_refusal` | 박정욱 님 리뷰 |
| `pc/fleet_core/fleet_core/traffic/zone/views.py` | `status_view` `fault_reason`에 `BASKET_CHECK` | 박정욱 님 리뷰 |
| `pc/fleet_core/fleet_core/traffic/api.py` | 프로토콜 두 메서드 | 박정욱 님 리뷰 |
| `pc/fleet_core/fleet_core/manager.py` | `set_basket_check` 입력, `reinstate` 두 길 | 박정욱 님 리뷰 |
| `pc/fleet_manager/fleet_manager/open_trips.py` (새) | `ListCaller`, `outside_rest_spot` (ROS 없음) | 주문·운영 관제 |
| `pc/fleet_manager/fleet_manager/adapters.py` | `list_open_trips_request` · `list_open_trips_answer` · `open_trips_in` | 박정욱 님 리뷰 |
| `pc/fleet_manager/fleet_manager/fleet_manager_node.py` | gate 초기값, 목록 클라이언트 · 흐름, 첫 위치, 확인 대기 걸기, 로그 | 박정욱 님 리뷰 |
| `pc/service_bridge/service_bridge/tools/board_trips_stub.py` | 파일 칸 넓힘, 파일 없을 때 주문판 따라 하기 | 주문·운영 관제 |
| 문서: `pc/fleet_manager/README.md`, `pc/service_bridge/README.md` | `RECOVERY_WAIT`, 대역 동작 | 주문·운영 관제 |

`base.py`는 설계 6장 목록에 있으나 고칠 일이 없다(`fault_reason`은 `views.py`, 자리 판정은 `open_trips.py`). 아래 "빌더 판단" 참고.

---

### Task 1: 교통 층 바구니 확인 대기 표시

**Files:**
- Modify: `pc/fleet_core/fleet_core/traffic/zone/robots.py:180-183` (칸 하나, `manual_hold` 옆)
- Modify: `pc/fleet_core/fleet_core/traffic/zone/calls.py` (`set_basket_check`를 `set_manual_hold` 옆에, `_robot_info` `eligible`)
- Modify: `pc/fleet_core/fleet_core/traffic/zone/health.py` (`basket_check_refusal`, `reinstate_refusal` 옆)
- Modify: `pc/fleet_core/fleet_core/traffic/zone/views.py:76` (`fault_reason`)
- Modify: `pc/fleet_core/fleet_core/traffic/api.py` (프로토콜)
- Test: `pc/fleet_core/test/test_zone_basket_check.py` (새)

**Interfaces:**
- Produces:
  - `Robot.basket_check: bool = False` — 재시작 뒤 바구니 확인 대기(C-01 F-18). 새 호출만 받지 않는다. 길 · 목표 · 점유는 그대로.
  - `TrafficApi.set_basket_check(robot: str, on: bool) -> None` — 모르는 로봇은 아무것도 안 함.
  - `TrafficApi.basket_check_refusal(robot: str) -> str` — 확인 대기 길로 풀 수 없는 까닭. 표시가 없으면 `"{robot} is not waiting for a basket check"`, 고장(`m.health.fault`가 있음)이면 `"{robot} is {fault}, clear it first"`, `m.goal is not None`이면 `"{robot} is moving"`(이 문장은 Task 2가 `NOT_STOPPED`로 가른다, 상수 `BASKET_CHECK_MOVING = "is moving"`을 health.py에 둠). 풀 수 있으면 `""`.
  - `status_view(robot)["fault_reason"]` = `m.health.fault_reason or _COMM_REASON.get(comm, "") or ("BASKET_CHECK" if m.basket_check else "")`. 값은 health.py 이웃 상수 `BASKET_CHECK = "BASKET_CHECK"`(traffic/mission.py에 둠).

- [ ] **Step 1: 실패하는 시험 쓰기** — `test_zone_basket_check.py`. `test_manager`의 `make` · `call` · `drive`와 `test_mode_block.ticks` 틀을 쓰고 `core.traffic`을 직접 부른다.

```python
def test_a_pode_waiting_for_a_basket_check_is_not_called():
    core, _ = make({"r1": "P-1"})
    core.traffic.set_basket_check("r1", True)
    call(core, 1000); out = ticks(core)
    assert not moves_to(out, "r1") and core.robot_view("r1")["phase"] != "FILLING"

def test_another_pode_takes_the_call_meanwhile():
    core, _ = make({"r1": "P-1", "r2": "P-2"})
    core.traffic.set_basket_check("r1", True); call(core, 1000)
    drive(core, ("r1", "r2"), lambda: core.robot_view("r2")["phase"] == "FILLING")

def test_it_keeps_its_zones_and_goal():
    # r1을 도는 중(이동 goal 있음)에 표시 → 같은 goal_id, held 그대로
    ...
    assert core.traffic.robot_view("r1")["goal_id"] == before_goal
    assert core.traffic.robot_view("r1")["held"] == before_held

def test_the_status_shows_basket_check_without_a_fault():
    core, _ = make({"r1": "P-1"}); core.traffic.set_basket_check("r1", True)
    v = core.traffic.status_view("r1")
    assert (v["fault"], v["fault_reason"]) == ("NONE", "BASKET_CHECK")   # NO_FAULT 값 그대로

def test_a_fault_hides_the_basket_check_reason():
    # 표시 뒤 core.traffic.on_robot_fault("r1", "ROBOT_ERROR")
    assert core.traffic.status_view("r1")["fault_reason"] == "ROBOT_ERROR"

def test_basket_check_refusal_reasons():
    # 표시 없음 → "not waiting"; 표시 + 서 있음 → ""; 표시 + goal 있음 → "is moving"; 표시 + ERROR → "clear it first"
    # 모르는 로봇 → set_basket_check는 예외 없이 아무것도 안 함
```

- [ ] **Step 2: 실패 확인** — Run: `FC` `test/test_zone_basket_check.py`. Expected: `AttributeError: ... set_basket_check`.

- [ ] **Step 3: 구현** — 위 Interfaces대로. `eligible`은 `and not m.manual_hold`에 `and not m.basket_check`를 붙인다(한 줄, `feat/s7-dock-front`의 179행 근처와 겹치지 않게 그 줄만). `api.py` 프로토콜에 두 메서드와 한 줄 설명(`set_manual_hold` 아래).

- [ ] **Step 4: 통과 확인** — `FC` 같은 파일 PASS, 이어서 `FC` 인자 없이(`test_traffic_api.py` 포함) 전부 PASS.

- [ ] **Step 5: 커밋**

커밋 전 점검: `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` (따로 한 명령)

```bash
git add pc/fleet_core/fleet_core/traffic/zone/robots.py pc/fleet_core/fleet_core/traffic/zone/calls.py \
  pc/fleet_core/fleet_core/traffic/zone/health.py pc/fleet_core/fleet_core/traffic/zone/views.py \
  pc/fleet_core/fleet_core/traffic/mission.py pc/fleet_core/fleet_core/traffic/api.py \
  pc/fleet_core/test/test_zone_basket_check.py
git commit -m "feat(traffic): 재시작 뒤 바구니 확인 대기 표시 basket_check (C-01 F-18)"
```

---

### Task 2: `FleetManager` — 확인 대기 입력과 [다시 투입] 두 길

**Files:**
- Modify: `pc/fleet_core/fleet_core/manager.py` (`set_basket_check` 새 입력, `reinstate` · `_reinstate_problem` 고침)
- Test: `pc/fleet_core/test/test_reinstate_paths.py` (새), `pc/fleet_core/test/test_input_reject.py`(기존 reinstate 시험 그대로 통과 확인)

**Interfaces:**
- Consumes (PR 1): `FleetManager.recover_trips(board_ids: frozenset[str], trips: tuple[OpenTripIn, ...]) -> None`, `FleetManager.has_revived_hold(robot: str) -> bool`, `orchestrator.on_basket_checked(robot: str, basket: str)`, `OpenTripIn(trip_id, status, reason, robot_id, items, placed, missing)` (`fleet_core.common.commands`). Task 1의 `set_basket_check` · `basket_check_refusal` · `BASKET_CHECK_MOVING`.
- Produces:
  - `FleetManager.set_basket_check(robot: str, on: bool) -> None` — `_input("set_basket_check", robot, on)`, 모르는 로봇 · 청소 로봇은 `_reject`. 교통 층에 넘긴 뒤 `_pump()`.
  - `FleetManager.reinstate(robot, basket, note="") -> bool` 동작(시그니처 그대로):
    1. 지금 검사(모르는 로봇 · basket 값 · 락 풀림) 그대로.
    2. `has_revived_hold(robot)`이 참이면 `ORDER_STATE`, 까닭 `"{robot} still has a revived hold, finish it first"` (두 길 공통).
    3. **격리 길**(`traffic.reinstate_refusal(robot) == ""`, 곧 `OUT_OF_SERVICE`이고 쥔 구역 없음): `if not self.traffic.reinstate(name)` 이면 `NOT_READY` 거절. 받은 뒤에만 `set_manual_hold(False)` · `on_robot_reinstated` · `ROBOT_REINSTATED` 사건(지금 그대로).
    4. **확인 대기 길**(격리 길이 아니고 `basket_check_refusal(robot) == ""`): `traffic.reinstate`를 부르지 않는다. `self.orchestrator.on_basket_checked(name, basket)` → `self.traffic.set_basket_check(name, False)` → INFO `ROBOT_REINSTATED` 사건, detail `f"basket check cleared, basket {basket}, keeps its route: {note}"`.
    5. 둘 다 아니면: 확인 대기 표시가 있고 까닭에 `BASKET_CHECK_MOVING`이 있으면 `NOT_STOPPED`, 표시가 있는 그 밖은 `NOT_READY`(그 까닭), 표시가 없으면 지금처럼 `reinstate_refusal`의 까닭으로 `NOT_READY`.
  - 확인 대기 길은 `FleetManager.basket_checked`(PR 1 공개 입력)를 부르지 않는다. `reinstate` 한 줄이 이미 기록되므로 안에서 공개 입력을 부르면 재생 때 두 번 들어간다.

- [ ] **Step 1: 실패하는 시험 쓰기** — `test_reinstate_paths.py`. `make`(test_manager), 되살린 보류는 PR 1 입력으로 만든다:

```python
HELD_R1 = OpenTripIn("T-1", "HELD", "FLEET_RESTART", "r1", {"A": 1}, {"A": 1}, {})

def recovered(core, trips=(HELD_R1,)):
    core.recover_trips(frozenset(t.trip_id for t in trips), tuple(trips))

def test_set_basket_check_is_recorded_and_unknown_robots_are_rejected():
    # record_to로 줄을 모음 → {"in": "set_basket_check", "args": ["r1", true]} 한 줄
    # set_basket_check("r9", True) → INPUT_REJECTED

def test_reinstate_waits_until_the_revived_hold_is_done_on_both_paths():
    # 확인 대기 길: recovered + set_basket_check(r1) → reinstate("r1","EMPTY") False, last_reinstate_code "ORDER_STATE"
    # 격리 길: 같은 상태에서 confirm_clear로 OUT_OF_SERVICE → 역시 "ORDER_STATE"

def test_a_waiting_pode_is_freed_without_a_new_robot_object():
    core, _ = make({"r1": "P-1"}); core.set_basket_check("r1", True)
    before = core.traffic._robots["r1"]
    assert core.reinstate("r1", "EMPTY", "checked") is True
    assert core.traffic._robots["r1"] is before and before.basket_check is False
    # 그 뒤 호출에 응함(call + drive → FILLING)

def test_the_waiting_path_keeps_route_goal_and_zones():
    # r1이 이동 goal을 받은 직후 표시 → 그 goal에 성공을 넣고 정지 → reinstate
    # 기대: robot_view의 held · destination이 reinstate 앞뒤로 같음

def test_a_moving_pode_is_refused_not_stopped():
    # 표시 + 이동 goal 진행 중 → False, code "NOT_STOPPED", 표시 유지

def test_an_isolated_pode_goes_the_old_way_and_loses_the_mark():
    # 표시 + on_robot_fault → confirm_clear(r1, 쥔 구역) → reinstate True
    # traffic._robots["r1"]는 새 객체, basket_check False, ROBOT_REINSTATED 사건 "on the map at its next report"

def test_the_order_core_hears_the_basket_only_on_the_waiting_path():
    # orchestrator.on_basket_checked를 감싼 spy: 확인 대기 길 → [("r1","EMPTY")], 격리 길 → []

def test_replay_gives_the_same_output():
    # record_to(파일)로 recover_trips · set_basket_check · tick · reinstate(두 길) · tick을 기록
    # tools/replay.py의 replay(path) → result.compared and result.same (test_node_inbox의 REPLAY 사용 꼴)
```

- [ ] **Step 2: 실패 확인** — `FC` `test/test_reinstate_paths.py`. Expected: `AttributeError: 'FleetManager' object has no attribute 'set_basket_check'`.

- [ ] **Step 3: 구현** — 위 Interfaces 순서대로. `_reinstate_problem`은 `(code, problem, path)`를 돌려주도록 넓히거나 `reinstate` 안에서 길을 정한다(빌더 선택, 기존 `test_input_reject.py` reinstate 시험의 까닭 문장 `"OUT_OF_SERVICE"` · `"holds"` · `"basket"`은 그대로 나와야 함).

- [ ] **Step 4: 통과 확인** — `FC` `test/test_reinstate_paths.py test/test_input_reject.py test/test_traffic_api.py` PASS, 이어서 `FC` 전부 PASS.

- [ ] **Step 5: 커밋**

커밋 전 점검: `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` (따로 한 명령)

```bash
git add pc/fleet_core/fleet_core/manager.py pc/fleet_core/test/test_reinstate_paths.py
git commit -m "feat(fleet): 바구니 확인 대기 입력, [다시 투입]을 격리 · 확인 대기 길로 나눔 (C-01)"
```

---

### Task 3: 목록 부르기 상태 `ListCaller` (ROS 없음)

**Files:**
- Create: `pc/fleet_manager/fleet_manager/open_trips.py`
- Test: `pc/fleet_manager/test/test_open_trips.py` (새, ROS 없이 돎)

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class ListAsk: number: int; epoch: int`
  - `@dataclass(frozen=True) class Recovered: board_ids: frozenset[str]; trips: tuple`  (trips는 받은 그대로, 변환은 노드가 adapters로)
  - `class ListCaller(first_s: float, max_s: float, reply_limit_s: float, rand=random.random)`
    - `start(epoch: int, now: float) -> None` — 새 세대로 처음부터(단계 0, 기다리던 요청 버림, 끝남 표시 지움). PR 4가 모드 전환 때 다시 부른다.
    - `stop() -> int | None` — 시작 전 상태로 되돌림(기다리던 요청 · 주문판 · 끝남 표시 · 단계를 지움). 기다리던 요청이 있었으면 그 번호를 돌려준다(노드가 `remove_pending_request`). 그 뒤 온 옛 번호의 답은 `answer`가 `None`. PR 4가 모드 전환 시작 때 부른다. 시험: `test_stop_drops_the_board_and_the_old_answer`.
    - `on_board(board_ids: frozenset[str]) -> None` — 최신 주문판 id.
    - `due(now: float, ready: bool) -> ListAsk | None` — 시작했고, 끝나지 않았고, 기다리는 요청이 없고, `now >= next_at`, `ready`, 주문판이 있으면 새 번호로 하나. 그때의 주문판을 그 번호에 묶는다. `ready`가 거짓이면 단계를 늘리지 않는다.
    - `expire(now: float) -> int | None` — 기다리던 요청이 `reply_limit_s`를 넘겼으면 실패로 보고 그 번호를 돌려준다(노드가 `remove_pending_request`).
    - `answer(number: int, now: float, accepted: bool | None, trips=()) -> Recovered | None` — 모르는 · 옛 번호는 `None`이고 아무것도 바꾸지 않는다. `accepted`가 참이면(빈 목록 포함) 끝남으로 두고 `Recovered(그 번호의 주문판, tuple(trips))`. 거짓 · `None`이면 실패.
    - 실패 간격: `min(first_s * 2 ** step, max_s) * _factor(rand)`를 실패 시각부터, 그 뒤 `step += 1`(report_queue `_fail`과 같은 식, `from fleet_manager.goal_tracker import _factor`).
    - `waiting(now) -> str` — `""`(시작 전 · 끝남), `"board"`(주문판 없음), `"list"`(그 밖).
    - `done: bool` 속성.
  - `outside_rest_spot(site, x: float, y: float, tolerance_m: float) -> bool` — `site.nearest_node(x, y)`의 이름이 `site.parking`에 있고 거리 ≤ `tolerance_m`이면 False, 아니면 True.

- [ ] **Step 1: 실패하는 시험 쓰기** — `rand=lambda: 0.5`(배수 1.0), `rand=lambda: 0.0`(0.8), `lambda: 1.0`(1.2).

```python
def caller(rand=lambda: 0.5):
    return ListCaller(1.0, 10.0, 3.0, rand)

def test_no_request_before_a_board_and_each_request_takes_the_board_it_was_sent_with():
    c = caller(); c.start(4, 0.0)
    assert c.due(0.0, True) is None and c.waiting(0.0) == "board"
    c.on_board(frozenset({"A"})); a1 = c.due(0.0, True)
    assert a1 == ListAsk(1, 4)
    c.on_board(frozenset({"A", "B"}))
    assert c.answer(1, 0.5, False) is None            # 실패 → 1 s 뒤
    assert c.due(0.9, True) is None
    a2 = c.due(1.5, True)
    assert c.answer(a2.number, 1.6, True, ["t"]) == Recovered(frozenset({"A", "B"}), ("t",))

def test_intervals_grow_one_two_four_eight_ten_ten():
    # 실패 시각 t마다 다음 요청 가능 시각 - t == [1, 2, 4, 8, 10, 10]

@pytest.mark.parametrize("r, gap", [(0.0, 0.8), (1.0, 1.2)])
def test_intervals_carry_twenty_percent_jitter(r, gap): ...

def test_no_reply_in_three_seconds_counts_as_a_failure():
    # a = due(0); expire(2.9) is None; expire(3.0) == a.number; 다음은 4.0에

def test_a_late_answer_to_an_old_request_is_dropped():
    # a1 보냄 → expire로 실패 → a2 보냄 → answer(a1.number, ..., True) is None, done False
    # → answer(a2.number, ..., True) 는 Recovered

def test_an_empty_accepted_list_is_a_success():
    # answer(n, t, True, []) == Recovered(board, ())

def test_not_ready_does_not_grow_the_interval():
    # due(t, ready=False) 여러 번 → 그 뒤 첫 실패 간격이 1 s

def test_start_again_drops_the_old_request_and_restarts():
    # a1(epoch 4) 보냄 → start(5, t) → answer(a1.number, …, True) is None → 다음 due는 ListAsk(_, 5)

def test_waiting_says_list_after_a_board():
    ...

@pytest.mark.parametrize("xy, outside", [
    ((0.12, 0.10), False),        # P-1 위
    ((0.12 + 0.14, 0.10), True),  # 0.14 m지만 가장 가까운 노드가 P-1이 아닌 자리는 밖 (v7 E-n 앞)
    ((0.12, 0.10 + 0.16), True),  # 0.16 m
])
def test_outside_rest_spot_on_v7(xy, outside):
    site = load_fleet_map("v7"); tol = load_params().arrival_tolerance_m
    assert outside_rest_spot(site, *xy, tol) is outside
```

v7 좌표 값은 `fleet_map_v7.yaml`(P-1 `0.12, 0.10`, E-1)을 읽고 맞춘다. 0.14 m 줄은 "가장 가까운 노드가 E-1"인 점으로 고른다(F-18 판정 세부: E-1 ~ E-3이 P-n에서 0.14 m).

- [ ] **Step 2: 실패 확인** — `FM` `test/test_open_trips.py`. Expected: `ModuleNotFoundError: fleet_manager.open_trips`.

- [ ] **Step 3: 구현** — 위 Interfaces. 모듈 머리 주석에 RQ-F1 2 · 3 · 5단계와 F-1 · F-11, "노드는 due · expire · answer만 부름(report_queue와 같은 꼴)".

- [ ] **Step 4: 통과 확인** — `FM` `test/test_open_trips.py` PASS.

- [ ] **Step 5: 커밋**

커밋 전 점검: `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` (따로 한 명령)

```bash
git add pc/fleet_manager/fleet_manager/open_trips.py pc/fleet_manager/test/test_open_trips.py
git commit -m "feat(fleet): list_open_trips 재시도 · 판정용 주문판 · 자리 판정 (C-01 RQ-F1)"
```

---

### Task 4: adapters — 목록 요청 · 답 · `OpenTripIn` 변환

**Files:**
- Modify: `pc/fleet_manager/fleet_manager/adapters.py` ("켜질 때 인사" 묶음 아래, `ListOpenTrips` import)
- Test: `pc/fleet_manager/test/test_adapters.py`

**Interfaces:**
- Consumes: PR 1 `OpenTripIn`.
- Produces:
  - `list_open_trips_request(epoch: int) -> ListOpenTrips.Request`
  - `list_open_trips_answer(response) -> tuple[bool, str, list]` — `(accepted, reason, list(response.trips))`.
  - `open_trips_in(trips) -> tuple[OpenTripIn, ...]` — 칸마다 `from_order_items`로 `items` · `placed` · `missing`, `trip_id` · `status` · `reason` · `robot_id`는 `str`. 순서는 받은 순서(`submitted_at` 순).
  - `board_ids(msg: OrderBoard) -> frozenset[str]` — `{o.order_id for o in msg.orders}`.

- [ ] **Step 1: 실패하는 시험 쓰기**

```python
def test_open_trips_become_core_inputs_in_order():
    t = OpenTrip(trip_id="T-1", status="HELD", reason="FLEET_RESTART", robot_id="pode1",
                 items=[OrderItem(kind="A", count=2)], placed=[OrderItem(kind="A", count=1)],
                 missing=[])
    assert adapters.open_trips_in([t, OpenTrip(trip_id="T-2", status="RECEIVED")]) == (
        OpenTripIn("T-1", "HELD", "FLEET_RESTART", "pode1", {"A": 2}, {"A": 1}, {}),
        OpenTripIn("T-2", "RECEIVED", "", "", {}, {}, {}))

def test_list_request_and_answer():
    assert adapters.list_open_trips_request(7).epoch == 7
    r = ListOpenTrips.Response(accepted=False, reason="INVALID_REQUEST")
    assert adapters.list_open_trips_answer(r) == (False, "INVALID_REQUEST", [])

def test_board_ids():
    assert adapters.board_ids(OrderBoard(orders=[Order(order_id="O-1"), Order(order_id="O-2")])) \
        == frozenset({"O-1", "O-2"})
```

- [ ] **Step 2: 실패 확인** — `FM` `test/test_adapters.py`. Expected: `AttributeError: module ... has no attribute 'open_trips_in'`.
- [ ] **Step 3: 구현** — 위 시그니처대로.
- [ ] **Step 4: 통과 확인** — `FM` `test/test_adapters.py` PASS.
- [ ] **Step 5: 커밋**

커밋 전 점검: `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` (따로 한 명령)

```bash
git add pc/fleet_manager/fleet_manager/adapters.py pc/fleet_manager/test/test_adapters.py
git commit -m "feat(fleet): list_open_trips 요청 · 답과 OpenTripIn 변환 (C-01)"
```

---

### Task 5: 노드 배선 — 켜질 때 닫기, 목록 흐름, 확인 대기 걸기, 배정 열기

**Files:**
- Modify: `pc/fleet_manager/fleet_manager/fleet_manager_node.py` (상수 `GATE_RECOVERY` · `RECOVERY_WAIT_LOG_S = 5.0`, `_create_interfaces` gate 초기값과 목록 클라이언트, `_on_robot_state` 첫 위치, `_on_order_board`, `_on_tick`에 `_step_recovery(now)`, 답 처리)
- Modify: `pc/fleet_manager/test/test_node_wiring.py` (`World`에 `list_open_trips` 서버), `pc/fleet_manager/test/test_mode_wiring.py` (`run` · `node_with_spied_sends`에서 `recovery`를 미리 지움)
- Test: `pc/fleet_manager/test/test_node_recovery.py` (새)

**Interfaces:**
- Consumes: Task 3 `ListCaller` · `ListAsk` · `Recovered` · `outside_rest_spot`, Task 4 adapters, Task 2 `FleetManager.set_basket_check`, PR 1 `FleetManager.recover_trips`, 기존 `set_dispatch_gate`, C-09a 뒤의 `_report_answered`(HELLO 분기에서 epoch를 받음).
- Produces (PR 4가 씀):
  - `GATE_RECOVERY = "recovery"`.
  - `self._open_trips: ListCaller` (`params.report_retry_s`, `params.report_retry_max_s`, `REPORT_REPLY_LIMIT_S`).
  - `self._list_client` (`ListOpenTrips`, `name("list_open_trips")`, inbox 그룹). `_report_clients`에 넣지 않는다(보고 대기열 · C-09a 동시 한도와 따로).
  - `self._first_pose: dict[str, tuple[float, float]]` — 운반 Pode마다 첫 비 `LOCALIZING` 보고 위치. `_on_robot_state` 맨 앞(침묵 · 도달 검사 전)에서 채운다.
  - `_finish_recovery(found: Recovered) -> None` — ① `core.recover_trips(found.board_ids, adapters.open_trips_in(found.trips))` ② 확인 대기 대상 = `status == "HELD"`이고 `robot_id`가 운반 로봇인 건의 `robot_id`(모르는 이름은 WARN 로그만) ∪ 운반 Pode 중 `_first_pose`가 없거나 `outside_rest_spot(...)`인 것, 이름 순으로 `core.set_basket_check(r, True)` ③ `self._gate.discard(GATE_RECOVERY)`, `core.set_dispatch_gate(self._gate)` ④ INFO 한 줄 `f"recovered epoch {e}: {n} open trips, basket check {sorted(...)}, dispatch {state}"`.
- 흐름:
  - `_report_answered`의 HELLO 분기 뒤 `self._reports.epoch`가 처음 생기면 `self._open_trips.start(epoch, now)`.
  - `_on_order_board`는 지금 일에 더해 `self._open_trips.on_board(adapters.board_ids(msg))`.
  - `_step_recovery(now)`(틱마다, `_flush_reports` 앞): 시간 넘김 → future 버리고 INFO `f"list_open_trips epoch={e} got no reply in 3 s, will ask again"`; `due(now, client.service_is_ready())` → `call_async`, 답은 `_post(self._list_answered, ask)`; 복구 중이면 5초마다 `f"RECOVERY_WAIT {waiting}: dispatch closed until the open trips are back (RQ-F1)"`. 시각은 `time.monotonic()`(MODE_WAIT와 같음).
  - `_list_answered(ask, future)`: 예외는 `accepted=None`. `INVALID_REQUEST`면 ERROR `f"list_open_trips epoch={ask.epoch} refused INVALID_REQUEST: another fleet may have said Hello; check there is one fleet process and restart it (F-11)"`, 그 밖의 거절은 INFO `f"... refused {reason}, will ask again"`. `answer(...)`가 `Recovered`면 `_finish_recovery`.

- [ ] **Step 1: 기존 시험이 새 동작에서 깨지는지 먼저 확인하고 기대를 고침**
  - `test_node_wiring.World`: `ListOpenTrips` 서버(`name("list_open_trips")`, 같은 그룹). `self.open_list_accepted = True`, 답은 `epoch == 1`일 때 `accepted` 그대로, 목록은 마지막으로 `publish()`한 주문판의 주문을 `OpenTrip(trip_id=order_id, status="RECEIVED", items=…)`로. `publish()`가 그 목록을 기억한다(진짜 브리지처럼 주문판 = 열린 건).
  - `test_mode_wiring.run` · `node_with_spied_sends`: 노드를 만든 직후 `fms._gate.discard("recovery"); fms.core.set_dispatch_gate(fms._gate)` 한 줄과 주석 "복구는 test_node_recovery가 봄". 그래야 기존 `dispatch_gate == frozenset()` 기대가 그대로 맞는다.
  - `test_node_inbox.py`의 `opening == ["set_dispatch_gate", "set_mode_wait"]`는 그대로여야 한다(gate 값만 바뀜).

- [ ] **Step 2: 실패하는 시험 쓰기** — `test_node_recovery.py`. 그래프 시험(도메인 조건 `pytestmark`는 test_node_wiring과 같게). 작은 `Bridge` 노드가 `hello`(epoch 1) · `report_trip` · `list_open_trips`(설정: `trips`, `delay_s`, `reject_n`(DB_ERROR), `no_reply_n`, `wrong_epoch`, 받은 요청 시각 · epoch 기록) · `/system/mode` TEST · 주문판 발행을 하고, `Pode` 노드가 `RobotState`(위치 · state 설정)와 `set_mode` 서버를 낸다. 로봇은 `pode1`, `pode2`, `tick_hz:=50`.

```python
def test_dispatch_starts_closed_by_mode_and_recovery(graph): 
    assert graph.fms.core.dispatch_gate >= {"mode", "recovery"}   # 만든 직후

def test_the_list_is_asked_after_hello_and_a_board_then_dispatch_opens(graph):
    # 주문판 [O-1] → 목록 [O-1 RECEIVED] → wait_for(gate == frozenset())
    # recover_trips 기록 spy: board_ids == {"O-1"}, trips == (OpenTripIn("O-1","RECEIVED",…),)

def test_no_list_request_before_a_board(graph):
    # 주문판을 내지 않고 3 s → bridge.list_asked == [], 로그에 "RECOVERY_WAIT board"

def test_retries_follow_one_two_four_seconds_after_db_errors(graph):
    # reject_n=3 → 요청 시각 차가 [≈1, ≈2, ≈4] (±20% + 틱 여유 0.15 s), 넷째에 열림

def test_no_reply_is_retried_and_its_late_answer_is_dropped(graph):
    # no_reply_n=1(첫 요청은 4 s 뒤에야 답) → 3 s에 둘째 요청 → recover_trips 호출 1번

def test_invalid_request_logs_an_error_and_keeps_asking_without_a_new_hello(graph):
    # wrong_epoch → ERROR 로그에 "INVALID_REQUEST", 요청 2번 이상, hello 요청은 1번, gate에 "recovery"

def test_an_empty_list_opens_dispatch(graph): ...

def test_recovery_input_goes_in_once(graph):
    # 여러 번 거절 뒤 성공 → recover_trips spy 길이 1

def test_basket_check_goes_on_the_held_pode_and_podes_off_their_spot(graph):
    # pode1은 P-1, pode2는 P-2에서 0.3 m 떨어진 곳. 목록 [T-9 HELD robot pode1]
    # → set_basket_check spy == [("pode1", True), ("pode2", True)], /fleet/robots의 fault_reason == "BASKET_CHECK"

def test_a_pode_that_never_left_localizing_waits_for_a_basket_check(graph):
    # pode2는 state LOCALIZING만 냄 → 확인 대기

def test_a_pode_on_its_spot_after_localizing_is_free(graph):
    # pode2: 처음 LOCALIZING(엉뚱한 위치) → IDLE(P-2) → 확인 대기 아님
```

시간 비교 시험(재시도 간격)은 `ListCaller`에 `rand=lambda: 0.5`를 넣을 수 있게 노드 생성자 인자 `list_rand=None`을 두거나, 시험이 노드를 만든 뒤 `fms._open_trips = ListCaller(..., rand=lambda: 0.5)`로 바꾼다(후자 권장, 생성자 인자 늘리지 않음).

- [ ] **Step 3: 실패 확인** — `FM` `test/test_node_recovery.py`. Expected: 첫 시험 FAIL(`"recovery"` 없음).

- [ ] **Step 4: 구현** — 위 Interfaces · 흐름대로. `_open_after_settle`의 로그는 지금 그대로(`closed by recovery`로 나옴).

- [ ] **Step 5: 통과 확인** — `FM` `test/test_node_recovery.py test/test_node_wiring.py test/test_mode_wiring.py test/test_node_inbox.py test/test_system_mode.py` PASS, 이어서 `FM` 인자 없이 전부 PASS. `FC` 전부 PASS.

- [ ] **Step 6: 커밋**

커밋 전 점검: `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` (따로 한 명령)

```bash
git add pc/fleet_manager/fleet_manager/fleet_manager_node.py pc/fleet_manager/test/test_node_recovery.py \
  pc/fleet_manager/test/test_node_wiring.py pc/fleet_manager/test/test_mode_wiring.py
git commit -m "feat(fleet): 켜질 때 배정 닫고 list_open_trips로 되살린 뒤 확인 대기를 걸고 엶 (C-01 RQ-F1)"
```

---

### Task 6: 대역 — 파일 칸 넓힘, 파일 없을 때 주문판 따라 하기, 대역으로 노드 시험

**Files:**
- Modify: `pc/service_bridge/service_bridge/tools/board_trips_stub.py` (`load_trips`, 생성자, `_on_list_open`, 머리 주석)
- Modify: `pc/service_bridge/README.md` (대역 `list_open_trips` 옵션 절)
- Test: `pc/service_bridge/test/test_board_trips_stub.py`, `pc/fleet_manager/test/test_node_recovery_stub.py` (새)

**Interfaces:**
- Produces:
  - `load_trips`가 파일 항목의 선택 칸 `reason`(기본 `""`) · `robot_id`(`""`) · `placed` · `missing`(`{}`)을 읽는다. 지금 파일은 그대로 읽힌다.
  - `--open-trips`도 `--trips`도 없으면 `list_open_trips`는 마지막으로 본 `/central/orders`(contract 키 `order_board`)의 주문을 `status="RECEIVED"`, `trip_id = order_id`, `items` 그대로 돌려준다(가짜 central + 대역에서 F-1이 모든 주문을 끝난 건으로 굳히지 않게). 주문판을 아직 못 봤으면 빈 목록. `list_board_trips`(central용)는 지금 그대로.
  - 시작 로그에 "list_open_trips: 주문판 따라 함"을 적는다.

- [ ] **Step 1: 실패하는 시험 쓰기**
  - `test_board_trips_stub.py`:
    - `test_load_trips_reads_robot_reason_placed_missing(tmp_path)` — `{"trip_id":"T-1","items":{"A":2},"status":"HELD","reason":"FLEET_RESTART","robot_id":"pode1","placed":{"A":1},"submitted_at":…}` → 그 칸이 OpenTrip에 실림, `missing == []`.
    - `test_open_list_mirrors_the_board_without_files(stub_env)` — 대역(파일 없음)에 `OrderBoard([O-1 {A:1}])`를 내고 Hello → epoch로 `list_open_trips` → `[("O-1","RECEIVED",{"A":1})]`.
    - `test_open_list_uses_the_file_when_given(stub_env)` — `--open-trips`가 있으면 주문판과 상관없이 파일.
  - `test_node_recovery_stub.py`(설계 7장 PR 3 줄): 같은 프로세스에 `BoardTripsStub`(`from service_bridge.tools.board_trips_stub import BoardTripsStub, load_trips`)과 `FleetManagerNode`, 작은 Pode 발행기(P-1, IDLE, TEST, `set_mode` 서버)를 띄운다.
    - `test_stub_open_trips_held_pode_waits_for_basket_check` — `open_trips`=HELD pode1 → gate에서 `recovery`가 빠지고 pode1 `fault_reason == "BASKET_CHECK"`.
    - `test_stub_list_delay_and_reject_are_retried` — `list_delay=1.0, list_reject=2` → 열림까지 요청 3번(대역 로그 또는 fleet 로그로 셈).
    - `test_stub_list_no_reply_keeps_dispatch_closed` — `list_no_reply=True` → 8 s 동안 gate에 `recovery`, fleet INFO "got no reply" 2줄 이상.
    - `test_stub_wrong_epoch_logs_error_and_keeps_closed` — `list_wrong_epoch=True` → ERROR 로그 "INVALID_REQUEST", gate에 `recovery`.
    - `test_stub_empty_open_list_opens` — `open_trips=[]` → 열림.

- [ ] **Step 2: 실패 확인** — `SB` 끝에 `pc/service_bridge/test/test_board_trips_stub.py`, `FM` `test/test_node_recovery_stub.py`. Expected: 새 칸 · 따라 하기 FAIL.
- [ ] **Step 3: 구현** — 대역에 `OrderBoard` 구독(콜백은 기본 그룹, 마지막 주문판만 기억). `open_trips is None and trips == []`(둘 다 파일 없음)일 때만 따라 한다. README 대역 절에 한 단락과 HELD 파일 예시 한 줄.
- [ ] **Step 4: 통과 확인** — `SB` 전부 PASS(시작 기준 수를 적어 둠), `FM` `test/test_node_recovery_stub.py` PASS.
- [ ] **Step 5: 커밋**

커밋 전 점검: `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` (따로 한 명령)

```bash
git add pc/service_bridge/service_bridge/tools/board_trips_stub.py pc/service_bridge/README.md \
  pc/service_bridge/test/test_board_trips_stub.py pc/fleet_manager/test/test_node_recovery_stub.py
git commit -m "feat(stub): 목록 파일에 로봇 · 사유 · 수량 칸, 파일 없으면 주문판 따라 함 (C-01 PR 3 시험)"
```

---

### Task 7: 실행 안내와 끝 점검

**Files:**
- Modify: `pc/fleet_manager/README.md` (실행 절: 켜질 때 `RECOVERY_WAIT list` · `RECOVERY_WAIT board` · `MODE_WAIT`가 나오고 브리지 · 대역이 없으면 배정이 없음(F-7), 바구니 확인 대기와 [다시 투입] 두 길, `list_open_trips` 재시도 값)

- [ ] **Step 1: README 고치기** — 위 내용 한 절. 값은 Global Constraints 그대로(1 → 2 → 4 → 8 → 10초 ±20%, 3초, 5초 로그 간격, 0.15 m).
- [ ] **Step 2: 전체 시험** — `FC` 전부, `FM` 전부, `SB` 전부 PASS. 가짜 시나리오 하나: `bash tools/sim/run_scenarios.sh`(시나리오 하나로 줄이는 인자가 있으면 그것) → 대역 로그에 `list_open_trips`가 답하고 fleet 로그에 `recovered epoch` 한 줄, 주문이 끝까지 감.
- [ ] **Step 3: 커밋**

커밋 전 점검: `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` (따로 한 명령)

```bash
git add pc/fleet_manager/README.md
git commit -m "docs(fleet): 재시작 복구 대기 로그와 [다시 투입] 두 길 안내 (C-01)"
```

병합 때(사용자): fleet 개발 요청 사람용 · AI용 0장과 로드맵에 PR 3 상태 한 줄(설계 6장, 그 회차 문서 담당).

---

## 빌더 판단 (설계와 코드가 어긋나 이 계획이 정한 것)

1. **재시도 간격 함수를 새로 만들지 않음:** 설계 5-5의 2번은 `report_queue`에 ±20%가 없다고 적었으나 코드(`report_queue._fail`)는 이미 `min(first_s * 2**step, max_s) * goal_tracker._factor(rand)`(±20%, 상한 `report_retry_max_s` 10초)다. 같은 식 · 같은 파라미터 · `_factor`를 `ListCaller`에서 다시 쓴다(C-09a도 같은 것을 씀).
2. **`base.py`는 고치지 않음:** `fault_reason`은 `traffic/zone/views.py:76`에서 만들고, 자리 판정은 ROS 없는 `open_trips.outside_rest_spot`에 둔다. 칸은 `robots.py`, 상수는 `mission.py`.
3. **대기 · 충전 자리 = `site.parking`:** v7에서 `P-n`이 충전 칸이기도 하다. "가장 가까운 노드가 `P-n`"을 "가장 가까운 지도 노드가 `site.parking`에 있음"으로 일반화했다.
4. **첫 위치 = 노드가 켜진 뒤 첫 비 `LOCALIZING` 보고:** fleet만 다시 켜면 Pode는 `LOCALIZING`을 거치지 않을 수 있어 "벗어난 뒤"를 이렇게 읽었다.
5. **[다시 투입] 갈림은 `FleetManager.reinstate` 안:** 기록 한 줄(`reinstate`)로 재생되게 하고, 확인 대기 길은 PR 1의 공개 입력 `basket_checked` 대신 `orchestrator.on_basket_checked`를 직접 부른다(공개 입력을 안에서 부르면 재생 때 두 번 들어감). PR 1의 `basket_checked`는 이 PR에서 부르는 곳이 없다.
6. **되살린 보류가 남았으면 격리 길도 거절(`ORDER_STATE`):** 설계는 격리 길을 "지금 그대로"라 했지만 RQ-F3 끝 줄("재시작 뒤 바구니 확인 대기 Pode는 되살린 보류가 끝난 뒤에만")에 맞췄다.
7. **"멈춰 있음" = 교통 층 `m.goal is None`:** 아니면 `NOT_STOPPED`. 확인 대기 길의 사건은 새 코드 없이 `ROBOT_REINSTATED`(INFO, detail로 구분).
8. **표시 켜기는 새 기록 입력 `FleetManager.set_basket_check`:** 공통 안내는 교통 층 메서드만 적었으나 노드가 교통 층을 직접 바꾸면 기록 · 재생을 벗어난다.
9. **대역이 파일 없을 때 주문판을 따라 함:** 그렇지 않으면 가짜 central + 대역(`run_scenarios.sh`, `pc.launch.py bridge_stub`)에서 F-1이 모든 주문을 끝난 건으로 굳혀 배정이 0이 된다. 대역 `load_trips`도 `robot_id` · `reason` · `placed` · `missing`을 읽게 넓힌다(지금은 버림).
10. **기존 노드 시험 손봄:** `World`에 목록 서버(주문판 = 열린 건), `test_mode_wiring`은 `recovery`를 미리 지움.
11. **`ListCaller.start(epoch, now)`를 다시 부를 수 있게 둠:** PR 4(모드 전환)가 같은 길을 재사용한다(F-20 판정용 주문판 규칙은 PR 4가 `on_board`에 거르는 조건을 더함).

## 사용자에게 물은 것 (결정 12-10)

1. 빌더 판단 6 그대로: 되살린 보류가 남은 격리 Pode의 [다시 투입]도 `ORDER_STATE`로 거절(RQ-F3 끝 줄). 설계 5-5의 6번은 계획 커밋 때 함께 고침.
2. 빌더 판단 9 그대로: 대역이 파일 없을 때 `/central/orders`를 열린 건으로 돌려주는 것을 기본 동작으로 함(새 옵션 없음).
