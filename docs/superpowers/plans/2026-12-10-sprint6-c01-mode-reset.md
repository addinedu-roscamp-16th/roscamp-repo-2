# C-01 ⑤ 모드 전환 리셋 (RQ-F7, PR 4) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 실행 중에 `/system/mode`가 바뀌면 fleet이 프로세스를 다시 켜지 않고 배정을 닫고 → 주문 코어를 리셋하고 → 새 `boot_id`로 `Hello` → PR 3의 복구 길(목록 · 되살리기 · 바구니 확인 대기)을 그대로 타고 → 로봇 모드를 맞춘 뒤 `MODE_SWITCHED`(못 끝내면 `MODE_SWITCH_INCOMPLETE`)를 낸다.

**Architecture:** 판단은 ROS 없는 새 모듈 `mode_switch.py`(`ModeSwitch`)에 모은다. `/central/state` 상태 바뀜과 주문판 도착을 순번 · 시각과 함께 잠깐 보관하고, F-20 원문대로 "이번 전환의 `SYNCING` → `RUNNING` → 주문판"이 갖춰졌는지, 30초 안에 끝났는지를 정한다. 노드는 감지(`_on_system_mode`) · 리셋 시작(`_start_mode_switch`) · 틱마다 진행 확인(`_step_mode_switch`)만 하고, 보고 대기열은 `idle()` · `restart(boot_id)` 두 메서드를 얻는다. 대역(`board_trips_stub`)은 모드 바꾸기와 가짜 `/central/state`를 낸다.

**Tech Stack:** Python 3.12, ROS 2 Jazzy(rclpy), pytest.

**Spec:** `docs/superpowers/specs/2026-12-10-sprint6-c01-recovery-design.md` (3판, 사용자 승인 12-10) 5-6 전체, 4-4, 7장 PR 4. 근거: `reports/스프린트_6회차/개발요청_fleet_시험모드_재시작복구_2026-12-07_AI용.md` RQ-F7 표(179-190행, 특히 187행 "같은 전환만" 원문), 5장 시험 줄 388-403행.

**브랜치:** `feat/sprint6-c01-mode-reset` — PR 3 브랜치 `feat/sprint6-c01-fleet` 위에서 만든다.

**선행(병합 순서):** C-05 #58 → C-01 ①(`feat/sprint6-c01-bridge`, contract 1.8 + `BASKET_CHECK` 커밋) → **C-09a**(`feat/sprint6-c09a-report-event`: `report_queue.py`에 사건 칸 `EVENT`(`ReportEvent`, `MAX_EVENTS=200`), 노드에 `/bridge/report_event` 클라이언트 · `_queue_event`) → PR 1(`feat/sprint6-c01-core`) → PR 3(`feat/sprint6-c01-fleet`) → 이 PR. 이 계획의 `report_queue.py` · 노드 행 번호는 C-09a가 들어가기 전(HEAD `da0fc14`) 기준이므로, 시작할 때 PR 3 브랜치에서 다시 찾는다.

## Global Constraints

- **contract · 메시지 형 변경 없음.** `MODE_SWITCHED` · `MODE_SWITCH_INCOMPLETE`(contract `reason_codes.event`, 명세 2.2)과 `/central/events`(`FleetEvent`, QoS `EVENT`) · `/central/state`(키 `central_state`, `CentralState`, QoS `LATCHED`, `not_in_fake`)는 이미 있다. 새 이름이 필요해지면 짓지 말고 맨 끝 "사용자에게 물을 것"에 적는다.
- 사건은 기존 `/central/events`로만 낸다(`EventOut` → `_dispatch`). `/bridge/report_event`에 따로 넣지 않는다. C-09a가 들어가면 WARN 이상은 `_queue_event`가 브리지로도 보내므로 `MODE_SWITCH_INCOMPLETE`는 관리자 알림이 된다. 따로 할 일 없음.
- 주문 코어 입력은 PR 1이 만든 것만 쓴다: `FleetManager.set_dispatch_gate(reasons)`, `FleetManager.reset_orders() -> None`(입력 `ResetOrders`, `manager_record._input` 경유). 배정 열림 이름 값은 `"mode"` · `"recovery"` · `"mode_switch"`.
- 감지: 이전 시스템 모드가 있고(None 아님) 새 값이 다를 때만 리셋. 처음 받는 값은 리셋이 아니다(F-13, RQ-F2 그대로).
- 리셋 순서(5-6): `mode_switch`를 배정 열림에 더함 → 보고 대기열 확인 → 남았으면 `MODE_SWITCH_INCOMPLETE`(WARN, `detail="report queue not empty"`) 내고 멈춤(배정은 닫힌 채), **대기열이 비는 첫 틱에 같은 전환으로 리셋을 한 번 이어서 함**(사용자 12-10, 그 사이 모드가 또 바뀌면 새 전환이 이김, 30초는 이어서 시작한 때부터) → 비었으면 `recovery`도 더하고 `reset_orders()` → 새 `boot_id`(uuid4)로 `Hello` → PR 3 복구 길.
- **보고 대기열 "비었음"은 `TRIP` · `ORDER` 칸만 본다.** `HELLO` · `COMMAND`(관리 명령 결과) · `EVENT`(C-09a 사건)는 뺀다. 사건 하나로 전환이 막히면 안 된다(사용자 12-10).
- 같은 전환만(F-20 원문): `/central/state`를 늘 구독하고 상태 **바뀜**만 기록(central은 1초마다 같은 상태를 다시 냄). 이번 전환의 `SYNCING` = 리셋 시작 뒤 본 것, 리셋 시작 때 이미 `SYNCING`인 것, 새 `/system/mode`를 받기 직전 **5초** 안에 본 것. 그 `SYNCING` 뒤 `RUNNING`, 그 뒤 주문판만 판정용. 그것들이 리셋 시작 전에 왔어도 씀. 그 밖의 주문판과 이전 전환의 응답은 쓰지 않음.
- 완료: `mode_switch`는 PR 3 되살리기 입력이 들어간 뒤 지움. 배정 열림이 비고 켜진 로봇이 모두 새 모드를 보고하면 `MODE_SWITCHED`(INFO, `detail="mode=… epoch=… open_trips=… offline=…"`, `키=값` 빈칸으로 나눔). 리셋 시작 **30초** 안에 못 끝나면 `MODE_SWITCH_INCOMPLETE`(WARN, 빠진 것을 `detail`에) 한 번, 그 뒤 끝나면 `MODE_SWITCHED`.
- 사건 `source`는 기존 fleet 사건과 같이 `adapters.SOURCE`(`fleet_manager`)를 쓴다(`event_to_msg` 그대로).
- 리셋 중 들어온 강제 입력은 지금처럼 시스템 모드 기준(`judge_test_only`). 고치지 않음.
- 박정욱 님 PR 리뷰 파일: `fleet_manager_node.py` · `mode_sync.py` · 새 `mode_switch.py`. `report_queue.py` · `board_trips_stub.py`는 사용자 파일.
- 문서 · 주석 · 커밋 메시지는 한국어. 커밋은 경로를 하나씩 `git add`. 커밋 메시지 끝 줄 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- 커밋 단계마다 먼저: 커밋 전 점검 `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` (따로 한 명령).
- 주문 코어 동작은 바꾸지 않으므로 `orders/pseudocode.md`는 고치지 않는다. 명세 3.1(웹 칸)도 바꾸지 않는다.
- DB 비밀번호 파일(`~/.pgpass`, `design/db/secrets/`)은 열지 않음. `git stash` 쓰지 않음.
- 시험 명령(worktree 뿌리에서):
  - fleet_manager: `source /opt/ros/jazzy/setup.bash && source /home/ane/dev_ws/roscamp-repo-2/install/setup.bash && export ROS_DOMAIN_ID=77 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST && cd pc/fleet_manager && PYTHONPATH=$PWD/../fleet_core:$PWD:$PYTHONPATH python3 -m pytest -q -p no:cacheprovider <파일>` (이하 "FM 시험")
  - 대역: `source /opt/ros/jazzy/setup.bash && source /home/ane/dev_ws/roscamp-repo-2/install/setup.bash && PYTHONPATH=$PWD/pc/fleet_core:$PYTHONPATH IFP_PG_DSN=service=ifp_test_admin ~/venv/iponic/bin/python -m pytest pc/service_bridge/test/test_board_trips_stub.py -q -p no:cacheprovider` (이하 "대역 시험"). 전체 브리지 시험은 마지막 Task에서 `pc/service_bridge/test` 전체(약 4분). `pc/fleet_core/test`와 같은 pytest 실행에 넣지 않는다.

## Review Focus

1. **리셋 직전에 보낸 `Hello`의 늦은 답**: 옛 `boot_id`의 답(옛 epoch)이 리셋 뒤에 오면 대기열 epoch가 되거나 목록 부르기를 시작하면 안 된다 → Task 1 `test_a_hello_answer_from_before_the_restart_is_ignored`, Task 3 `test_a_late_hello_answer_from_before_the_switch_starts_nothing`.
2. **대기열에 사건 · 관리 명령 결과만 남음**: 리셋이 막히면 안 된다(사용자 12-10) → Task 1 `test_events_and_command_results_do_not_count_as_pending_reports`, Task 3 `test_a_queued_event_alone_does_not_stop_the_switch`.
3. **30초 안에 모드가 두 번 바뀜(TEST → NORMAL → TEST)**: 앞 전환의 30초가 `MODE_SWITCH_INCOMPLETE`를 내거나 앞 전환의 회복이 끝을 알리면 안 되고, 새 epoch로 `MODE_SWITCHED` 하나만 → Task 2 `test_a_second_switch_replaces_the_first`, Task 3 `test_two_switches_in_a_row_each_get_a_new_epoch`.
4. **오래전 `RUNNING`과 1초마다 다시 오는 같은 상태**: 리셋 6초 전 이전 `SYNCING` → `RUNNING`이 있고 이번에 `SYNCING`이 없으면 판정용 주문판이 없어야 하고, 되풀이 `RUNNING`은 바뀜으로 세지 않는다 → Task 2 `test_a_syncing_older_than_five_seconds_does_not_count`, `test_repeated_states_are_not_changes`.
5. **같은 모드가 다시 옴(LATCHED 다시 받기 · 브리지 재시작) · 빈 모드**: 리셋을 시작하지 않는다 → Task 3 `test_the_same_or_an_empty_mode_starts_no_switch`.

---

## 파일 구조

| 파일 | 할 일 | 담당 |
|---|---|---|
| `pc/fleet_manager/fleet_manager/report_queue.py` | `idle()` · `restart(boot_id)` | 사용자 |
| `pc/fleet_manager/fleet_manager/mode_switch.py` (새) | 전환 판단(ROS 없음): central 바뀜 · 주문판 기록, 판정용 주문판 허락, 30초, 사건 | 박정욱 님 리뷰 |
| `pc/fleet_manager/fleet_manager/mode_sync.py` | `switch_gaps(now)`: 켜졌는데 못 맞춘 로봇 · 꺼진 로봇 | 박정욱 님 리뷰 |
| `pc/fleet_manager/fleet_manager/fleet_manager_node.py` | `/central/state` 구독, 감지 · 리셋 시작 · 틱 진행, PR 3 자리에 세 줄 | 박정욱 님 리뷰 |
| `pc/fleet_manager/README.md` | 동시성 표 구독 목록에 `central_state` | 박정욱 님 리뷰 |
| `pc/service_bridge/service_bridge/tools/board_trips_stub.py` | `--no-mode` · `--switch-mode MODE:SECONDS` · 가짜 `/central/state` | 사용자 |
| `pc/service_bridge/README.md` | 대역 옵션 표 | 사용자 |
| 시험: `pc/fleet_manager/test/test_report_queue.py` · `test_mode_switch.py`(새) · `test_mode_sync.py` · `test_mode_switch_node.py`(새) · `test_system_mode.py` · `test_mode_wiring.py`, `pc/service_bridge/test/test_board_trips_stub.py` | | |

---

### Task 1: 보고 대기열 `idle()` · `restart(boot_id)`

**Files:**
- Modify: `pc/fleet_manager/fleet_manager/report_queue.py` (`ReportQueue`, `take_applied` 아래)
- Test: `pc/fleet_manager/test/test_report_queue.py`

**Interfaces:**
- Consumes: C-09a의 `EVENT` 칸 · `EventReport` · `add_event`.
- Produces:
  - `ReportQueue.idle() -> bool` — `TRIP` · `ORDER` 칸이 하나도 없으면 True. `HELLO` · `COMMAND` · `EVENT` 칸은 보지 않는다.
  - `ReportQueue.restart(boot_id: str) -> list[int]` — `epoch`를 None으로, `HELLO` 칸을 새 `boot_id`로 새로 만들고(`step=0`, `next_at=0.0`), 답을 기다리던 `HELLO` 요청을 `_requests`에서 지워 그 번호를 돌려준다(노드가 `remove_pending_request`). `report_n`(`_n`)은 이어 센다(IR-22). `COMMAND` · `EVENT` 칸과 그 요청은 그대로 둔다(epoch를 싣지 않음, 새 epoch를 받은 뒤 다시 나감).

- [ ] **Step 1: 실패하는 시험 쓰기** — 기존 `new_queue` · `ready_queue` · `trip` · `cmd` · `READY`를 쓴다. `READY`에 `EVENT: True`(C-09a가 이미 넣었으면 그대로).

```python
def event(eid="e-1", level="WARN"):
    return EventReport(eid, level, "fleet_manager", "X", "", "", "", 0.0)


def test_an_empty_queue_is_idle():
    assert ready_queue().idle() is True


@pytest.mark.parametrize("status", ["ASSIGNED", SHIPPED])
def test_a_trip_or_order_report_makes_it_busy(status):
    q = ready_queue()
    q.add(trip() if status == "ASSIGNED" else ReportOrderCmd("T-1", "pode1", SHIPPED, {"A": 1}, {}, ""))
    assert q.idle() is False


def test_events_and_command_results_do_not_count_as_pending_reports():
    q = ready_queue()
    q.add_command(cmd())
    q.add_event(event())
    assert q.idle() is True


def test_restart_sends_a_new_hello_and_holds_reports_until_its_epoch():
    q = ready_queue()
    q.add(trip("T-1"))
    [t] = q.due(1.0, READY)
    q.answer(t.key, 1.1, True, reason="APPLIED")
    assert q.restart("boot-2") == []
    assert q.epoch is None
    q.add(trip("T-2"))
    [h] = q.due(2.0, READY)
    assert (h.kind, h.payload) == (HELLO, "boot-2")
    q.answer(h.key, 2.1, True, 8)
    [t2] = q.due(2.2, READY)
    assert (t2.payload.epoch, t2.payload.n) == (8, 2)   # 번호는 이어 셈


def test_a_hello_answer_from_before_the_restart_is_ignored():
    q = new_queue()
    [h] = q.due(0.0, READY)
    assert q.restart("boot-2") == [h.key]
    assert q.answer(h.key, 0.5, True, 7) is None
    assert q.epoch is None
    [h2] = q.due(0.6, READY)
    assert h2.payload == "boot-2"


def test_restart_keeps_waiting_command_results_and_events():
    q = ready_queue()
    q.add_command(cmd())
    q.add_event(event())
    q.restart("boot-2")
    [h] = q.due(1.0, READY)                                      # epoch 전에는 Hello만
    assert h.kind == HELLO
    q.answer(h.key, 1.1, True, 8)
    assert sorted(s.kind for s in q.due(1.2, READY)) == [COMMAND, EVENT]
```

- [ ] **Step 2: 실패 확인** — FM 시험 `test/test_report_queue.py -k "idle or busy or restart or pending_reports"`. Expected: FAIL `AttributeError: 'ReportQueue' object has no attribute 'idle'`.

- [ ] **Step 3: 구현** — `idle()`: `not any(s.kind in (TRIP, ORDER) for s in self._slots.values())`. `restart(boot_id)`: 위 Produces대로. 모듈 머리 설명 끝에 "모드 전환(RQ-F7): `restart`로 새 `boot_id` Hello. 옛 Hello의 늦은 답은 모르는 번호로 버려짐" 한 줄.

- [ ] **Step 4: 통과 확인** — FM 시험 `test/test_report_queue.py test/test_report_flush.py`. Expected: 모두 PASS.

- [ ] **Step 5: 커밋** — 커밋 전 점검(따로 한 명령) 뒤

```bash
git add pc/fleet_manager/fleet_manager/report_queue.py
git add pc/fleet_manager/test/test_report_queue.py
git commit -m "feat(fleet): 보고 대기열 idle · restart — 모드 전환 리셋용, 사건 · 명령 결과는 비었음 판단에서 뺌 (C-01 ⑤ RQ-F7)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: 전환 판단 `ModeSwitch` + `ModeSync.switch_gaps`

**Files:**
- Create: `pc/fleet_manager/fleet_manager/mode_switch.py`
- Modify: `pc/fleet_manager/fleet_manager/mode_sync.py` (`pods_settled` 아래)
- Test: `pc/fleet_manager/test/test_mode_switch.py` (새), `pc/fleet_manager/test/test_mode_sync.py`

**Interfaces:**
- Consumes: `fleet_core.common.commands.EventOut(level, code, detail, robot="")` (C-09a가 칸을 더했으면 기본값 그대로).
- Produces (`mode_switch.py`, ROS 없음, 시각은 부르는 쪽이 `time.monotonic()`으로 줌):
  - 상수 `SWITCH_LIMIT_S = 30.0`, `CENTRAL_LEAD_S = 5.0`, `KEPT_STATES = 20`(보관하는 central 바뀜 수), `MODE_SWITCHED = "MODE_SWITCHED"`, `MODE_SWITCH_INCOMPLETE = "MODE_SWITCH_INCOMPLETE"`.
  - `class ModeSwitch(limit_s: float = SWITCH_LIMIT_S, lead_s: float = CENTRAL_LEAD_S)`
  - `.active -> bool` (property): 전환을 시작해 `MODE_SWITCHED`를 내기 전(멈춤 포함).
  - `.waiting_queue -> bool` (property): 대기열 때문에 멈춘 채 이어서 하기를 기다림.
  - `.mode -> str` (property): 이번 전환의 새 모드.
  - `.resume(now: float) -> None`: 멈춤을 풀고 30초를 `now`부터 다시 센다(앞서 낸 `report queue not empty` 경고와 따로, 30초 경고는 다시 한 번 낼 수 있음). 멈춤이 아니면 아무것도 안 함. central 기록 · "이번 전환의 `SYNCING`" 기준(`start` 때 순번 · 시각)은 그대로 둔다.
  - `.recovered -> bool` (property): 이번 전환에서 `on_recovered`를 받음.
  - `.on_central_state(state: str, now: float) -> None`: 직전 받은 값과 다를 때만 `(순번, now, state)`를 넣는다. 최근 `KEPT_STATES`개만 둔다.
  - `.on_board(now: float) -> None`: 마지막 주문판의 순번 · 시각만 둔다.
  - `.start(mode: str, now: float, queue_idle: bool) -> EventOut | None`: 이번 전환 값을 모두 새로 둔다(앞 전환은 버림). `queue_idle`이 거짓이면 멈춤으로 두고 `EventOut("WARN", MODE_SWITCH_INCOMPLETE, "report queue not empty")`를 돌려준다.
  - `.central_ready() -> bool`: 이번 전환의 `SYNCING`(규칙은 Global Constraints) 뒤의 `RUNNING`이 있고, 그 뒤 주문판이 있음.
  - `.board_usable() -> bool`: 전환 중이 아니면 True. 멈춤이면 False. 그 밖에는 `central_ready()`.
  - `.on_recovered(epoch: int, open_trips: int) -> None`: 전환 중 · 멈춤 아님일 때만 기록.
  - `.check(now: float, dispatch_open: bool, unsettled: list[str], offline: list[str]) -> EventOut | None`: 아래 Step 3.
- Produces (`mode_sync.py`): `ModeSync.switch_gaps(now: float) -> tuple[list[str], list[str]]` — (켜져 있는데 시스템 모드를 보고하지 않은 로봇, 꺼진 로봇), 이름순. 켜짐 = `seen_at`이 있고 `now - seen_at <= gap_s`. 팔이 모드를 보고하지 않으면(`arm`이고 `mode == ""`) 못 맞춘 것으로 세지 않는다(D-14 ③). 꺼짐 = 켜짐이 아닌 Pode · 팔.

- [ ] **Step 1: 실패하는 시험 쓰기** — `test_mode_switch.py`. 순번은 부른 순서이므로 시험은 부르는 순서로 "앞 · 뒤"를 만든다.

```python
from fleet_manager.mode_switch import ModeSwitch

S, R = "SYNCING", "RUNNING"


def started(sw=None, at=100.0, idle=True):
    sw = sw or ModeSwitch()
    assert sw.start("NORMAL", at, idle) is None
    return sw


def test_not_switching_every_board_is_usable():
    assert ModeSwitch().board_usable() is True


def test_syncing_running_board_after_the_start_is_usable():
    sw = started()
    assert sw.board_usable() is False
    sw.on_central_state(S, 101.0); sw.on_board(101.5)
    assert sw.board_usable() is False            # RUNNING 전 주문판
    sw.on_central_state(R, 102.0)
    assert sw.board_usable() is False            # RUNNING 뒤 주문판 아직 없음
    sw.on_board(103.0)
    assert sw.board_usable() is True


def test_central_that_finished_just_before_the_mode_counts():
    sw = ModeSwitch()
    sw.on_central_state(R, 10.0)
    sw.on_central_state(S, 96.0); sw.on_central_state(R, 97.0); sw.on_board(98.0)
    started(sw, at=100.0)
    assert sw.board_usable() is True


def test_a_syncing_older_than_five_seconds_does_not_count():
    sw = ModeSwitch()
    sw.on_central_state(S, 94.0); sw.on_central_state(R, 95.0); sw.on_board(99.0)
    started(sw, at=100.0)
    assert sw.board_usable() is False


def test_still_syncing_at_the_start_counts():
    sw = ModeSwitch()
    sw.on_central_state(S, 50.0)
    started(sw, at=100.0)
    sw.on_central_state(R, 101.0); sw.on_board(101.2)
    assert sw.board_usable() is True


def test_repeated_states_are_not_changes():
    sw = ModeSwitch()
    sw.on_central_state(S, 90.0); sw.on_central_state(R, 91.0)
    for t in range(92, 100):
        sw.on_central_state(R, float(t))          # 1초마다 같은 RUNNING
    started(sw, at=100.0)
    sw.on_board(100.5)
    assert sw.board_usable() is False


def test_a_full_queue_stops_with_one_warning():
    sw = ModeSwitch()
    ev = sw.start("NORMAL", 100.0, False)
    assert (ev.level, ev.code, ev.detail) == ("WARN", "MODE_SWITCH_INCOMPLETE", "report queue not empty")
    assert sw.active and sw.waiting_queue and not sw.board_usable()
    sw.on_recovered(2, 0)
    assert not sw.recovered
    assert sw.check(200.0, True, [], []) is None


def test_a_stopped_switch_resumes_once_and_counts_thirty_seconds_from_then():
    sw = ModeSwitch()
    sw.start("NORMAL", 100.0, False)
    sw.resume(150.0)
    assert not sw.waiting_queue and sw.mode == "NORMAL"
    sw.resume(151.0)                                        # 두 번째는 아무것도 안 함
    assert sw.check(179.9, False, [], []) is None           # 150부터 30초
    assert sw.check(180.0, False, [], []).detail == "mode=NORMAL missing=central,list"
    sw.on_central_state(S, 181.0); sw.on_central_state(R, 182.0); sw.on_board(183.0)
    sw.on_recovered(2, 0)
    assert sw.check(184.0, True, [], []).code == "MODE_SWITCHED"


def test_switched_when_recovered_open_and_settled():
    sw = started()
    sw.on_central_state(S, 101.0); sw.on_central_state(R, 102.0); sw.on_board(103.0)
    sw.on_recovered(2, 3)
    assert sw.check(104.0, False, [], []) is None          # 배정이 아직 닫힘
    assert sw.check(104.1, True, ["pode2"], []) is None    # 로봇이 아직 못 맞춤
    ev = sw.check(104.2, True, [], ["pode3"])
    assert (ev.level, ev.code, ev.detail) == (
        "INFO", "MODE_SWITCHED", "mode=NORMAL epoch=2 open_trips=3 offline=pode3")
    assert not sw.active and sw.check(105.0, True, [], []) is None


def test_incomplete_once_after_thirty_seconds_then_switched():
    sw = started()
    assert sw.check(129.9, False, ["pode2"], []) is None
    ev = sw.check(130.0, False, ["pode2"], [])
    assert (ev.level, ev.code, ev.detail) == (
        "WARN", "MODE_SWITCH_INCOMPLETE", "mode=NORMAL missing=central,list,pode2")
    assert sw.check(131.0, False, ["pode2"], []) is None
    sw.on_central_state(S, 132.0); sw.on_central_state(R, 133.0); sw.on_board(134.0)
    sw.on_recovered(2, 0)
    assert sw.check(135.0, True, [], []).code == "MODE_SWITCHED"


def test_a_second_switch_replaces_the_first():
    sw = started(at=100.0)
    sw.on_recovered(2, 0)                                   # 앞 전환의 회복
    assert sw.start("TEST", 110.0, True) is None
    assert not sw.recovered
    assert sw.check(135.0, True, [], []) is None            # 앞 전환의 30초(130)로 세지 않음
    assert sw.check(140.0, True, [], []).detail == "mode=TEST missing=central,list"
```

`test_mode_sync.py`에 더함:

```python
def test_switch_gaps_name_unmatched_and_offline_robots():
    s = sync()                                   # pode1 · pode2 · arm_ship
    s.on_system_mode("TEST")
    s.on_state("pode1", "NORMAL", "b1", 10.0)
    s.on_state("arm_ship", "", "a1", 10.0)       # 모드를 보고하지 않는 팔은 세지 않음
    assert s.switch_gaps(10.5) == (["pode1"], ["pode2"])
    s.on_state("pode1", "TEST", "b1", 11.0)
    assert s.switch_gaps(11.0) == ([], ["pode2"])
    assert s.switch_gaps(11.0 + RECONNECT_GAP_S + 0.1) == ([], ["arm_ship", "pode1", "pode2"])
```

- [ ] **Step 2: 실패 확인** — FM 시험 `test/test_mode_switch.py test/test_mode_sync.py`. Expected: FAIL `ModuleNotFoundError: fleet_manager.mode_switch`, `AttributeError: switch_gaps`.

- [ ] **Step 3: 구현** — 모듈 머리에 RQ-F7 · F-20 원문 요약과 "판단만 하고 ROS를 모름"을 적는다. 순번은 `on_central_state` · `on_board` · `start`가 함께 쓰는 하나의 카운터. `central_ready()`의 이번 `SYNCING`은 아래 셋 중 **가장 이른 것**:
  (가) 순번이 `start`보다 뒤인 `SYNCING`, (나) 시각이 `start_now - lead_s` 이상인 `SYNCING`, (다) `start` 직전 마지막 바뀜이 `SYNCING`이면 그것.
  `check()`:
  - 전환 중이 아니거나 멈춤(`waiting_queue`)이면 None.
  - `recovered and dispatch_open and not unsettled`면 끝냄(전환 중 아님) → `MODE_SWITCHED` INFO, `detail=f"mode={mode} epoch={epoch} open_trips={n} offline={','.join(offline)}"`(꺼진 로봇이 없으면 `offline=` 빈 값).
  - 아니고 `now - start_now >= limit_s`이고 아직 안 알렸으면 `MODE_SWITCH_INCOMPLETE` WARN 한 번, `detail=f"mode={mode} missing={','.join(missing)}"`. `missing` 순서: `central`(`central_ready()` 거짓), `list`(`recovered` 거짓), 못 맞춘 로봇 이름(받은 순서), 그래도 비었고 `dispatch_open` 거짓이면 `dispatch`.
  `switch_gaps`는 Produces대로.

- [ ] **Step 4: 통과 확인** — FM 시험 `test/test_mode_switch.py test/test_mode_sync.py`. Expected: 모두 PASS.

- [ ] **Step 5: 커밋** — 커밋 전 점검(따로 한 명령) 뒤

```bash
git add pc/fleet_manager/fleet_manager/mode_switch.py
git add pc/fleet_manager/fleet_manager/mode_sync.py
git add pc/fleet_manager/test/test_mode_switch.py
git add pc/fleet_manager/test/test_mode_sync.py
git commit -m "feat(fleet): 모드 전환 판단 ModeSwitch — 같은 전환의 central SYNCING · RUNNING · 주문판, 30초, 사건 (C-01 ⑤ RQ-F7 · F-20)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: 노드 연결 — 감지 · 리셋 · `/central/state` · 진행 확인

**Files:**
- Modify: `pc/fleet_manager/fleet_manager/fleet_manager_node.py` — 상수(108행 `GATE_MODE` 옆), `_create_interfaces`(302-318행 운영 모드 묶음), `_on_system_mode`(470행), `_on_order_board`(537행), `_on_tick`(816-831행, `_sync_modes` 뒤), PR 3이 둔 복구 자리 세 곳
- Modify: `pc/fleet_manager/README.md` (동시성 표 "받은 편지함 그룹" 구독 목록에 `central_state`)
- Test: `pc/fleet_manager/test/test_mode_switch_node.py` (새), 고침: `test_system_mode.py`, `test_mode_wiring.py`

**Interfaces:**
- Consumes:
  - Task 1 `ReportQueue.idle()` · `restart(boot_id)`, Task 2 `ModeSwitch` 전부 · `ModeSync.switch_gaps`.
  - PR 1: `FleetManager.reset_orders() -> None`, `FleetManager.set_dispatch_gate(reasons)`, `FleetManager.dispatch_gate`.
  - **PR 3이 둔 것** (`2026-12-10-sprint6-c01-fleet.md` Task 3 · Task 5 Produces에 맞춤):
    - (가) 노드 상수 `GATE_RECOVERY = "recovery"`.
    - (나) `self._open_trips.stop() -> int | None`(`ListCaller`, 시작 전으로 되돌리고 기다리던 요청 번호를 돌려줌 — 노드가 `self._list_client.remove_pending_request`) — 이후 옛 목록 답은 `answer`가 `None`으로 버린다. 새 epoch가 생기면 PR 3 흐름(`_report_answered` HELLO 분기)이 `self._open_trips.start(epoch, now)`를 다시 부른다.
    - (다) `_on_order_board`의 `self._open_trips.on_board(adapters.board_ids(msg))` 줄 — `self._switch.board_usable()`이 거짓이면 이 줄을 건너뛴다(`ListCaller.due`는 주문판이 없으면 요청을 미룸).
    - (라) `_finish_recovery(found: Recovered)`의 ③(`recovery` 지움) 직후 — 여기서 `self._switch.on_recovered(self._reports.epoch, len(found.trips))`를 부른다.
    - (마) PR 3은 목록 부르기를 "`self._reports.epoch`가 처음 생김"에 시작한다(맞음). `restart(boot_id)`가 epoch를 None으로 되돌리므로 새 Hello 답에서 다시 시작되는지 시험으로 확인(Review Focus 1).
- Produces:
  - 상수 `GATE_MODE_SWITCH = "mode_switch"`.
  - `self._switch: ModeSwitch` (`_create_interfaces`에서 `ModeSync` 옆에 만듦).
  - `/central/state` 구독: `name("central_state")`, `self._qos("central_state")`, 받은 편지함 그룹, `partial(self._post, self._on_central_state)`.
  - `_on_central_state(self, msg: CentralState) -> None`: `self._switch.on_central_state(msg.state, time.monotonic())`.
  - `_start_mode_switch(self, mode: str) -> None`, `_step_mode_switch(self, now: float) -> None` (아래).

- [ ] **Step 1: 실패하는 시험 쓰기** — `test_mode_switch_node.py`. 그래프 없이 진짜 `FleetManagerNode`를 만들고(`test_mode_wiring.node_with_spied_sends`와 같은 틀: `rclpy.init(args=["--ros-args", "-p", "robots:=[pode1]"])`), 보고 클라이언트는 `test_report_flush._ReportClient`와 같은 가짜로 바꾼다(`fms._report_clients = {k: _ReportClient() for k in fms._report_clients}`). 사건은 `fms._dispatch`를 감싸 `EventOut`만 모은다. 시각은 `fms._switch`에 직접 넣고, `_step_mode_switch(now)`에 같은 시계(`time.monotonic()` 기준 + 오프셋)를 준다.

```python
def test_the_first_mode_is_not_a_switch(node):
    fms, events = node
    fms._on_system_mode(SystemMode(mode="TEST"))
    assert GATE_MODE_SWITCH not in fms.core.dispatch_gate and not fms._switch.active


def test_the_same_or_an_empty_mode_starts_no_switch(node):
    fms, events = node
    fms._on_system_mode(SystemMode(mode="TEST"))
    boot = fms._fleet_boot_id
    for mode in ("TEST", ""):
        fms._on_system_mode(SystemMode(mode=mode))
    assert fms._fleet_boot_id == boot and not fms._switch.active


def test_a_new_mode_closes_dispatch_resets_orders_and_hellos_with_a_new_boot_id(node):
    fms, events = node
    resets = spy(fms.core, "reset_orders")
    fms._on_system_mode(SystemMode(mode="TEST"))
    old = fms._fleet_boot_id
    fms._on_system_mode(SystemMode(mode="NORMAL"))
    assert {"mode", "mode_switch", "recovery"} <= fms.core.dispatch_gate
    assert resets == [()] and fms._fleet_boot_id != old
    fms._flush_reports(fms._now())
    assert fms._report_clients[HELLO].requests[-1].boot_id == fms._fleet_boot_id


def test_reports_left_in_the_queue_stop_the_switch(node):
    fms, events = node
    resets = spy(fms.core, "reset_orders")
    fms._on_system_mode(SystemMode(mode="TEST"))
    fms._reports.add(ReportTripCmd("T-1", "pode1", "ASSIGNED", {}, {}))
    old = fms._fleet_boot_id
    fms._on_system_mode(SystemMode(mode="NORMAL"))
    assert [(e.code, e.detail) for e in events] == [("MODE_SWITCH_INCOMPLETE", "report queue not empty")]
    assert resets == [] and fms._fleet_boot_id == old
    assert "mode_switch" in fms.core.dispatch_gate and "recovery" not in fms.core.dispatch_gate
    fms._step_mode_switch(time.monotonic() + 60.0)               # 아직 남음: 그대로
    assert len(events) == 1 and resets == [] and "mode_switch" in fms.core.dispatch_gate


def test_a_stopped_switch_goes_on_when_the_queue_empties(node):
    fms, events = node
    resets = spy(fms.core, "reset_orders")
    fms._on_system_mode(SystemMode(mode="TEST"))
    t = time.monotonic()
    fms._mode_sync.on_state("pode1", "TEST", "b1", t)
    fms._sync_modes(t)
    hello_and_epoch(fms, epoch=1)                 # 첫 Hello 답(epoch 1), 같은 파일 도우미
    fms._reports.add(ReportTripCmd("T-1", "pode1", "ASSIGNED", {}, {}))
    fms._flush_reports(fms._now())
    trip = fms._report_clients[TRIP].sent[-1]
    fms._on_system_mode(SystemMode(mode="NORMAL"))
    assert [e.code for e in events] == ["MODE_SWITCH_INCOMPLETE"] and resets == []
    trip.set_result(ReportTrip.Response(accepted=True, result="APPLIED"))
    fms._drain()                                  # 보고 답 → 대기열 빔
    old = fms._fleet_boot_id
    t = time.monotonic()
    fms._step_mode_switch(t)
    assert resets == [()] and fms._fleet_boot_id != old
    assert {"mode_switch", "recovery"} <= fms.core.dispatch_gate
    fms._step_mode_switch(t + 0.1)
    assert resets == [()]                         # 한 번만
    hello_and_epoch(fms, epoch=2)                 # 새 boot_id Hello → epoch 2 → PR 3이 목록 부르기 시작
    assert fms._open_trips.waiting(t + 0.2) != ""
    fms._switch.on_central_state("SYNCING", t + 0.3)
    fms._switch.on_central_state("RUNNING", t + 0.4)
    fms._switch.on_board(t + 0.5)
    finish_recovery(fms, epoch=2, trips=())
    fms._mode_sync.on_state("pode1", "NORMAL", "b1", t + 0.6)
    fms._sync_modes(t + 0.6)
    fms._step_mode_switch(t + 0.7)
    fms._step_mode_switch(t + 0.8)
    assert [(e.code, e.detail) for e in events][1:] == [
        ("MODE_SWITCHED", "mode=NORMAL epoch=2 open_trips=0 offline=")]


def test_a_new_mode_while_stopped_wins(node):
    fms, events = node
    resets = spy(fms.core, "reset_orders")
    fms._on_system_mode(SystemMode(mode="TEST"))
    fms._reports.add(ReportTripCmd("T-1", "pode1", "ASSIGNED", {}, {}))
    fms._on_system_mode(SystemMode(mode="NORMAL"))           # 멈춤
    fms._reports = ReportQueue(fms._fleet_boot_id, 1.0, 10.0, 3.0, 4)   # 대기열이 빈 것과 같게
    fms._on_system_mode(SystemMode(mode="TEST"))             # 새 전환이 바로 리셋
    assert resets == [()] and fms._switch.mode == "TEST"
    fms._step_mode_switch(time.monotonic())
    assert resets == [()]                                    # 앞 전환을 다시 이어 하지 않음


def test_a_queued_event_alone_does_not_stop_the_switch(node):
    fms, events = node
    resets = spy(fms.core, "reset_orders")
    fms._on_system_mode(SystemMode(mode="TEST"))
    fms._dispatch(EventOut("WARN", "SOMETHING", "x", "pode1"), fms._now())  # C-09a가 EVENT 칸에 넣음
    events.clear()
    fms._on_system_mode(SystemMode(mode="NORMAL"))
    assert resets == [()] and events == []


def test_a_late_hello_answer_from_before_the_switch_starts_nothing(node):
    fms, events = node
    fms._on_system_mode(SystemMode(mode="TEST"))
    fms._flush_reports(fms._now())
    old_hello = fms._report_clients[HELLO].sent[-1]
    fms._on_system_mode(SystemMode(mode="NORMAL"))
    assert old_hello in fms._report_clients[HELLO].removed
    old_hello.set_result(Hello.Response(accepted=True, epoch=1))
    fms._drain()
    assert fms._reports.epoch is None
    # PR 3의 목록 클라이언트(self._list_client)에 요청이 나가지 않음


def test_the_node_listens_to_the_latched_central_state():
    ...  # test_system_mode의 같은 시험 틀: subs["/central/state"].qos_profile.durability == TRANSIENT_LOCAL


def test_switched_after_recovery_with_this_switchs_central(node):
    fms, events = node
    fms._on_system_mode(SystemMode(mode="TEST"))
    t = time.monotonic()
    fms._mode_sync.on_state("pode1", "TEST", "b1", t)
    fms._sync_modes(t)
    fms._on_system_mode(SystemMode(mode="NORMAL"))
    t = time.monotonic()
    fms._switch.on_central_state("SYNCING", t + 0.1)
    fms._switch.on_central_state("RUNNING", t + 0.2)
    fms._switch.on_board(t + 0.3)
    assert fms._switch.board_usable()
    finish_recovery(fms, epoch=2, trips=())   # fms._finish_recovery(Recovered(frozenset(), ()))를 부르는 도우미
    fms._mode_sync.on_state("pode1", "NORMAL", "b1", t + 0.4)
    fms._sync_modes(t + 0.4)
    fms._step_mode_switch(t + 0.5)
    assert "mode_switch" not in fms.core.dispatch_gate
    fms._step_mode_switch(t + 0.6)
    assert [(e.code, e.detail) for e in events] == [
        ("MODE_SWITCHED", "mode=NORMAL epoch=2 open_trips=0 offline=")]


def test_no_central_for_thirty_seconds_keeps_dispatch_closed(node):
    fms, events = node
    fms._on_system_mode(SystemMode(mode="TEST"))
    fms._on_system_mode(SystemMode(mode="NORMAL"))
    t = time.monotonic()
    fms._step_mode_switch(t + 30.5)
    [ev] = events
    assert ev.code == "MODE_SWITCH_INCOMPLETE" and "central" in ev.detail.split("missing=")[1].split(",")
    assert {"mode_switch", "recovery"} <= fms.core.dispatch_gate


def test_two_switches_in_a_row_each_get_a_new_epoch(node):
    ...  # TEST → NORMAL → TEST: 부팅 id 셋이 모두 다르고, 두 번째 전환 뒤 Hello 요청의 boot_id는 마지막 것.
         # 첫 전환의 Hello future는 removed에 있음. 끝내면 MODE_SWITCHED 하나(mode=TEST).
```

`spy(obj, name)`는 부른 인자를 모으고 진짜 함수도 부르는 도우미(같은 파일). `hello_and_epoch(fms, epoch)`는 `_flush_reports`로 나간 마지막 Hello future에 `Hello.Response(accepted=True, epoch=epoch)`를 넣고 `_drain()`하는 도우미. `finish_recovery`는 PR 3 `_finish_recovery(Recovered(...))`를 부르는 도우미다.

고칠 기존 시험:
- `test_system_mode.py::test_a_mode_is_logged_once_per_change` — `SimpleNamespace`에 `_start_mode_switch=lambda mode: started.append(mode)`를 더하고 `assert started == ["NORMAL"]`(TEST는 첫 값).
- `test_mode_wiring.py::test_a_new_system_mode_closes_dispatch_again_until_every_pode_reports_it`(355행) · `test_a_mode_change_while_waiting_restarts_the_two_seconds`(377행) — 모드가 바뀌면 이제 `mode_switch` · `recovery`도 닫으므로, "배정이 열림" 확인을 `"mode" not in fms.core.dispatch_gate`로 바꾸고 `"mode_switch" in fms.core.dispatch_gate`를 더한다(2초 규칙 자체는 그대로). PR 3이 이 두 시험을 먼저 고쳤으면 그 모습에서 이어 고친다.

- [ ] **Step 2: 실패 확인** — FM 시험 `test/test_mode_switch_node.py test/test_system_mode.py test/test_mode_wiring.py`. Expected: FAIL `ImportError: GATE_MODE_SWITCH`, `AttributeError: _switch`.

- [ ] **Step 3: 구현**
  - `_on_system_mode`: 맨 앞에 `prev = self._mode_sync.system_mode`. 지금 몸통(바뀌면 `mode` 닫기 · 로그) 뒤, 바뀌었고 `prev is not None`이면 `self._start_mode_switch(msg.mode)`.
  - `_start_mode_switch(mode)`: (1) `self._gate.add(GATE_MODE_SWITCH)`, `set_dispatch_gate`. (2) `event = self._switch.start(mode, time.monotonic(), self._reports.idle())`; 사건이 있으면 `self._dispatch(event, self._now())` 하고 끝. 없으면 `self._reset_for_switch(prev, mode)`.
  - `_reset_for_switch(prev: str | None, mode: str) -> None`(처음 시작 · 이어서 하기가 함께 씀): (3) `self._gate.add(GATE_RECOVERY)`, `set_dispatch_gate`. (4) `self.core.reset_orders()`. (5) `self._fleet_boot_id = str(uuid.uuid4())`; `for key in self._reports.restart(self._fleet_boot_id)`: `self._pending.pop(key)`의 future를 그 클라이언트에서 `remove_pending_request`. (6) `n = self._open_trips.stop()`; `n`이 있으면 `self._list_client.remove_pending_request`. (7) INFO 한 줄 `f"MODE_SWITCH {prev}→{mode}: orders reset, hello with new boot_id {boot_id}, dispatch closed until the open trips are back"`(문구는 빌더 판단, 머리 `MODE_SWITCH`).
  - `_step_mode_switch(now)`: 맨 앞에 `self._switch.waiting_queue`이고 `self._reports.idle()`이면 `self._switch.resume(now)` 뒤 `self._reset_for_switch(None, self._switch.mode)`와 INFO 한 줄(`MODE_SWITCH report queue is empty now, going on with the switch to {mode}`). 그다음 `self._switch.recovered`이고 `GATE_MODE_SWITCH in self._gate`면 지우고 `set_dispatch_gate`. 그다음 `unsettled, offline = self._mode_sync.switch_gaps(now)`, `event = self._switch.check(now, not self.core.dispatch_gate, unsettled, offline)`, 있으면 `_dispatch(event, self._now())`. `_on_tick`에서 `self._sync_modes(time.monotonic())` 바로 뒤에 `self._step_mode_switch(time.monotonic())`.
  - `_on_order_board`: 주문 코어 줄 뒤, PR 3의 `self._open_trips.on_board(...)` 줄 **앞**에 `self._switch.on_board(time.monotonic())`(이 주문판이 `board_usable()`을 참으로 만들 수 있게 먼저 넣는다). 그다음 (다)의 조건.
  - PR 3 자리 (다) · (라)에 한 줄씩, (마) 확인.
  - README 동시성 표 구독 칸에 `central_state`.

- [ ] **Step 4: 통과 확인** — FM 시험 `test/test_mode_switch_node.py test/test_system_mode.py test/test_mode_wiring.py`, 그다음 FM 시험 `test` 전체. Expected: 모두 PASS(그래프 시험은 `ROS_DOMAIN_ID=77`이라 돎).

- [ ] **Step 5: 커밋** — 커밋 전 점검(따로 한 명령) 뒤

```bash
git add pc/fleet_manager/fleet_manager/fleet_manager_node.py
git add pc/fleet_manager/README.md
git add pc/fleet_manager/test/test_mode_switch_node.py
git add pc/fleet_manager/test/test_system_mode.py
git add pc/fleet_manager/test/test_mode_wiring.py
git commit -m "feat(fleet): 모드 전환 리셋 — 감지 · 배정 닫기 · 주문 코어 리셋 · 새 boot_id Hello · /central/state · MODE_SWITCHED (C-01 ⑤ RQ-F7)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: 대역 `--no-mode` · `--switch-mode` · 가짜 `/central/state`

**Files:**
- Modify: `pc/service_bridge/service_bridge/tools/board_trips_stub.py` (머리 설명, `BoardTripsStub.__init__`, `_on_central_state`, `build_parser`, `main`)
- Modify: `pc/service_bridge/README.md` (48-62행 대역 옵션 표 아래에 모드 · central 옵션 표)
- Test: `pc/service_bridge/test/test_board_trips_stub.py`

**Interfaces:**
- Produces:
  - `parse_switch(text: str) -> tuple[str, float]` — `"NORMAL:40"` → `("NORMAL", 40.0)`. 모드는 `TEST` · `NORMAL`만, 초는 0 이상. 아니면 `argparse.ArgumentTypeError`(CLI 종료 코드 2).
  - `central_plan(switch_at: list[float], lead_s: float, sync_s: float, stuck: bool) -> list[tuple[float, str]]` — 대역 시작부터 잰 (초, 상태) 바뀜 목록, 시각순. 처음 `(0.0, "SYNCING")`, `(sync_s, "RUNNING")`. 전환마다 `SYNCING`을 `max(0, at - lead_s)`에, `RUNNING`을 그 `+ sync_s`에(`stuck`이면 전환 뒤 `RUNNING` 없음).
  - CLI: `--no-mode`(시작 때 `/system/mode`를 내지 않음), `--switch-mode MODE:SECONDS`(여러 번 줄 수 있음, `action="append"`, 시작부터 SECONDS 뒤 `/system/mode`=MODE), `--fake-central-state`(가짜 `/central/state`를 1초마다 냄. 진짜 · 가짜 central이 이 토픽을 내면 쓰지 말 것), `--central-lead SEC`(기본 0, 전환보다 먼저 `SYNCING`), `--central-sync SEC`(기본 1.0), `--central-stuck`(전환 뒤 `RUNNING`을 내지 않음).
  - `BoardTripsStub(..., publish_mode: bool = True, switches: list[tuple[str, float]] = (), fake_central: bool = False, central_lead: float = 0.0, central_sync: float = 1.0, central_stuck: bool = False)`. 가짜 central `boot_id`는 대역이 켜질 때 `uuid.uuid4().hex`. `_on_central_state`는 이 값이면 무시(자기 발행에 `set_run_mode`를 보내지 않음).

- [ ] **Step 1: 실패하는 시험 쓰기** — 기존 `stub_env` · `_latched_mode` 틀.

```python
@pytest.mark.parametrize("text,want", [("NORMAL:40", ("NORMAL", 40.0)), ("TEST:0.5", ("TEST", 0.5))])
def test_parse_switch(text, want):
    from service_bridge.tools.board_trips_stub import parse_switch
    assert parse_switch(text) == want


@pytest.mark.parametrize("bad", ["NORMAL", "STOP:3", "TEST:-1", "TEST:x"])
def test_stub_cli_rejects_bad_switch(bad):
    from service_bridge.tools.board_trips_stub import main
    with pytest.raises(SystemExit) as e:
        main(["x", "--switch-mode", bad])
    assert e.value.code == 2


def test_central_plan_syncs_at_start_and_at_each_switch():
    from service_bridge.tools.board_trips_stub import central_plan
    assert central_plan([10.0], 0.0, 1.0, False) == [
        (0.0, "SYNCING"), (1.0, "RUNNING"), (10.0, "SYNCING"), (11.0, "RUNNING")]
    assert central_plan([10.0], 3.0, 1.0, False)[2:] == [(7.0, "SYNCING"), (8.0, "RUNNING")]
    assert central_plan([10.0], 0.0, 1.0, True)[2:] == [(10.0, "SYNCING")]


def test_stub_cli_mode_and_central_options():
    from service_bridge.tools.board_trips_stub import build_parser
    o = build_parser().parse_args(["--no-mode", "--switch-mode", "NORMAL:5", "--switch-mode", "TEST:9",
                                   "--fake-central-state", "--central-lead", "3",
                                   "--central-sync", "2", "--central-stuck"])
    assert (o.no_mode, o.switch_mode, o.fake_central_state, o.central_lead, o.central_sync,
            o.central_stuck) == (True, [("NORMAL", 5.0), ("TEST", 9.0)], True, 3.0, 2.0, True)
    d = build_parser().parse_args([])
    assert (d.no_mode, d.switch_mode, d.fake_central_state) == (False, None, False)


def test_no_mode_publishes_nothing(stub_env):
    c = stub_env(publish_mode=False)
    with pytest.raises(AssertionError):
        _latched_mode(c, timeout=1.5)


def test_switch_mode_publishes_the_new_mode_later(stub_env):
    c = stub_env(switches=[("NORMAL", 1.0)])
    assert _latched_mode(c).mode == "TEST"
    time.sleep(1.5)
    assert _latched_mode(c).mode == "NORMAL"        # 늦게 붙은 구독도 마지막 값(LATCHED)


def test_fake_central_state_goes_syncing_then_running(stub_env):
    c = stub_env(fake_central=True, central_sync=0.5)
    states = _central_states(c, 2.0)                 # 새 도우미: central_state QoS로 모은 state 값
    assert states[0] == "SYNCING" and "RUNNING" in states
```

- [ ] **Step 2: 실패 확인** — 대역 시험. Expected: FAIL `ImportError: parse_switch`, `TypeError: unexpected keyword 'publish_mode'`.

- [ ] **Step 3: 구현** — 0.1초 타이머 하나(`_on_schedule`)가 시작부터 지난 시간을 보고 때가 된 `switches`를 발행하고, `fake_central`이면 `central_plan`에서 지금 상태를 골라 바뀌면 바로, 아니어도 1초마다 `CentralState(boot_id, state, stamp)`를 낸다. 발행기는 `contract.name("central_state")` · `contract.qos("central_state")`. 시작 로그에 켠 옵션을 붙인다(기존 `opts` 방식). 머리 주석의 사용법 줄과 "하는 일"에 세 묶음을 더한다. README 표에 옵션 여섯 줄과 예 한 줄:
  `python -m service_bridge.tools.board_trips_stub --fake-central-state --switch-mode NORMAL:40 --switch-mode TEST:90`.

- [ ] **Step 4: 통과 확인** — 대역 시험. Expected: 모두 PASS.

- [ ] **Step 5: 커밋** — 커밋 전 점검(따로 한 명령) 뒤

```bash
git add pc/service_bridge/service_bridge/tools/board_trips_stub.py
git add pc/service_bridge/README.md
git add pc/service_bridge/test/test_board_trips_stub.py
git commit -m "feat(bridge-stub): --no-mode · --switch-mode · 가짜 /central/state — 모드 전환 리셋 시험용 (C-01 ⑤ RQ-F7)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: 대역으로 끝까지 돌려 보기 + 전체 시험

**Files:** 없음(확인만). 어긋나면 해당 Task로 돌아가 시험부터 더한다.

- [ ] **Step 1: 전체 시험** — FM 시험 `test` 전체, 대역 시험 명령의 파일 자리를 `pc/service_bridge/test`로 바꾼 브리지 전체(약 4분, 기준 589 passed + 이 PR이 더한 수), fleet_core 시험(PR 3 계획의 명령)을 따로. Expected: 모두 PASS.

- [ ] **Step 2: 대역 장면 S1(정상)** — 터미널 셋, 모두 `ROS_DOMAIN_ID=77`(로봇 망과 분리), 빌드 뒤 `source install/setup.bash`.
  - A: `python3 -m service_bridge.tools.board_trips_stub --fake-central-state --switch-mode NORMAL:60 --switch-mode TEST:120`
  - B: `ros2 launch iponic_bringup pc.launch.py use_fake:=true scenario:=<배속 1로 바꾼 시나리오> monitor:=false` (가짜 central은 `/central/state`를 내지 않으므로 A의 가짜 상태만 보임. `ros2 topic info /central/state`로 발행자 하나인지 확인)
  - C: `ros2 topic echo /central/events fleet_interfaces/msg/FleetEvent`
  Expected: 60초쯤 fleet 로그 `MODE_SWITCH TEST→NORMAL`, 대역 로그 `hello fleet boot_id=… epoch=2`, `list_open_trips` 한 번 이상, C에 `MODE_SWITCHED` `mode=NORMAL epoch=2 open_trips=0 offline=` 한 줄. 120초쯤 같은 것을 `epoch=3`, `mode=TEST`로. `MODE_SWITCH_INCOMPLETE` 없음. 대역 `report_trip`에 `DUPLICATE` 없음(대역은 늘 APPLIED이므로 fleet 로그로 확인).
- [ ] **Step 3: S2(central 먼저)** — A에 `--central-lead 3`. Expected: S1과 같음, `MODE_SWITCH_INCOMPLETE` 없음.
- [ ] **Step 4: S3(central 안 옴)** — A에 `--central-stuck`. Expected: 전환 30초 뒤 `MODE_SWITCH_INCOMPLETE` `mode=NORMAL missing=central,list` 한 번, `/fleet/robots` 배정 닫힘 유지.
- [ ] **Step 5: S4(늦은 목록 답)** — A에 `--list-delay 8 --switch-mode NORMAL:60 --switch-mode TEST:63 --fake-central-state`. Expected: 첫 전환의 목록 답은 fleet이 버리고(PR 3의 옛 답 버림 로그), 끝에 `MODE_SWITCHED` `mode=TEST epoch=3` 하나.
- [ ] **Step 6: 결과 남기기** — 네 장면의 사건 줄을 PR 설명에 붙인다. 커밋 없음.

---

## 빌더 판단(설계와 코드가 어긋나 정한 것)

1. 설계 6장 PR 4 파일 칸에 없는 `report_queue.py`를 고친다(RQ-F7 "새 세션" 줄의 파일 칸에는 있음). 새 `boot_id` Hello와 "비었음" 확인을 대기열 밖에서 할 수 없기 때문.
2. 판단을 새 ROS 없는 모듈 `mode_switch.py`로 뗀다(노드가 1288줄, `mode_sync.py` · `report_queue.py`와 같은 방식).
3. "켜진 로봇이 모두 맞춤"은 `ModeSync`의 Pode와 모드를 보고하는 팔을 센다. 모드를 보고하지 않는 팔은 세지 않는다(D-14 ③과 같게).
4. `MODE_SWITCH_INCOMPLETE`의 `detail` 꼴은 `mode=… missing=central,list,<로봇>`(빠진 것을 쉼표로), 대기열 멈춤은 RQ-F7 원문 그대로 `report queue not empty`. `MODE_SWITCHED`에서 꺼진 로봇이 없으면 `offline=` 빈 값.
5. **(정함, 사용자 12-10 — RQ-F7 원문 "멈춤"과 다름, fleet 개발 요청 16판에 적을 것)** 대기열 때문에 멈추면, 대기열이 비는 첫 틱에 같은 전환으로 리셋을 한 번 이어서 한다. `mode_switch`는 닫힌 채 두고, 그 사이 모드가 또 바뀌면 새 전환이 이기며, 30초는 이어서 시작한 때부터 센다.
6. 대역 옵션 이름 `--fake-central-state` · `--central-lead` · `--central-sync` · `--central-stuck`(설계는 "가짜 `/central/state` 발행"만 적음, contract 이름 아님). `--switch-mode`는 여러 번 줄 수 있다.
7. `report_n`은 리셋 뒤에도 이어 센다(IR-22 "fleet 안에서 1씩", 새 epoch라 이어 세도 비교에 문제 없음).
8. 사건 `source`는 RQ-F7 예시의 `fleet`이 아니라 기존 fleet 사건과 같은 `fleet_manager`(`adapters.SOURCE`).

## 사용자에게 물을 것

없음. 계획을 쓰며 물었던 두 가지는 사용자가 정했다(12-10).

1. **결정(12-10): 진짜 central(C-15 전)은 설계대로 둔다.** 지금 `central_node.py`는 `/system/mode`가 바뀌어도 `SYNCING`으로 돌아가지 않으므로(C-15, 범위 밖), 진짜 central과 함께 모드를 바꾸면 30초 뒤 `MODE_SWITCH_INCOMPLETE missing=central,list`가 나고 배정이 닫힌 채 남는다. C-15 전 모드 전환 시험은 대역으로만 한다(Task 5). 실물 안내에 "C-15 전에는 모드를 바꾸면 fleet 재시작"을 적는다(PR 설명과 fleet 개발 요청 16판).
2. **결정(12-10): 대기열 멈춤은 비면 한 번 이어서 한다.** 빌더 판단 5번, Task 2 `resume` · Task 3 `_step_mode_switch`. RQ-F7 원문 "멈춤"과 다르므로 fleet 개발 요청 16판에 적는다.
