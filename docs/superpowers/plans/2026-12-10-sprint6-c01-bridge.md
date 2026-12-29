# C-01 fleet 재시작 복구 ① 브리지 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 브리지에 fleet용 `list_open_trips` 서버(세대 번호 확인)를 열고, `Hello` 재시작 처리를 F-14 ①과 재배정 대기 유지에 맞추고, `ReportTrip`에 세대 막기(`STALE_EPOCH`)를 넣고, 대역에 fleet 복구 시험 옵션을 더한다.

**Architecture:** 목록은 `core/board_trips.py`의 `_read`를 central용과 함께 쓰고, 첫 문장에서 `bridge_session`을 `FOR SHARE`로 읽어 세대 번호를 확인한다. `Hello`의 `_hold_active`는 후보에서 로봇 없는 `FILLING_PAUSE`를 빼고 ASSIGNED만 RECEIVED로 되돌린다. 보고 트랜잭션은 맨 앞에 같은 `FOR SHARE` 읽기를 두어 다른 세대 보고를 `LATE_REPORT(STALE_EPOCH)`로 돌린다.

**Tech Stack:** Python 3.12, psycopg 3 · psycopg_pool, PostgreSQL, rclpy (ROS 2 Jazzy), pytest

**Spec:** `docs/superpowers/specs/2026-12-10-sprint6-c01-bridge-design.md` (2판, 사용자 승인 2026-12-10)

## Global Constraints

- contract 변경 없음: `contract.yaml` · `.srv` · `.msg`를 바꾸지 않는다. `ListOpenTrips` · `OpenTrip`은 그대로 쓴다.
- `list_board_trips`(central용)의 조건과 답은 바꾸지 않는다.
- 목록 세대 번호 불일치(세션 없음 · 번호 0 포함): `accepted=false`, `reason="INVALID_REQUEST"`, 빈 목록. 브리지 로그 WARN 한 줄에 받은 번호와 지금 번호(세션이 없으면 "없음").
- `node`는 `'fleet'` 고정(`core/hello.py`의 `NODE`와 같은 값).
- `bridge_session` `FOR SHARE` 권한(설계 5-3, Q-25): 목록 · 보고 · `Hello`는 모두 `main.py`의 같은 풀(`make_pool(dsn)`, 같은 DB 계정)을 쓰고 `Hello`가 이미 같은 줄을 `FOR UPDATE`로 잡으므로 권한이 같다(계획 작성 때 코드로 확인). 시험 계정(`ifp_test_admin`)으로는 권한 문제를 잡지 못하므로 새 DB 계정 · 풀을 더하지 않는다.
- 세대 막기: 보고의 `epoch`가 지금 세대와 다르거나 세션 줄이 없으면 아무것도 바꾸지 않고 `accepted=true`, `LATE_REPORT`, 사유 `STALE_EPOCH`. 알림 event_id는 지금 규칙 `LATE:{trip}:{epoch}:{n}`, 모르는 건이면 `trip_id`를 비운다.
- 판정 순서: 세대 막기 → 번호 비교(SB-01) → 값 검사 → 전이 검사.
- 보고 잠금 순서: `bridge_session`(FOR SHARE) → 7001 공유 → `orders` → `trip`. `Hello`는 `bridge_session`(FOR UPDATE) → 주문(`order_id` 순) → `trip`(`trip_id` 순) 그대로.
- `Hello` 재시작: ASSIGNED → RECEIVED(`robot_id` 비움, 이력 ASSIGNED → RECEIVED · 사유 `FLEET_RESTART` · actor `SYSTEM` · robot_id는 원래 로봇). 로봇 없는 `FILLING_PAUSE`는 잠그지도 바꾸지도 않음. FILLING · 로봇 있는 FILLING_PAUSE · TRANSPORTING은 지금처럼 HELD. 바꾸는 모든 건의 번호는 `(새 epoch, 0)`. `trip_dispatch`는 건드리지 않는다.
- 대역의 `ReportTrip`에는 세대 막기를 넣지 않는다. 모드 관련 대역 옵션은 넣지 않는다(⑤ 묶음).
- fleet 코드(`report_queue.py` · 주문 코어)는 바꾸지 않는다.
- 문서와 주석은 한국어. 문서에 새 사람 이름을 쓰지 않는다(기존 담당자 표기는 그대로).
- 고치지 않는 파일: `reports/스프린트_6회차/주문-운영-로드맵.md`, `reports/스프린트_6회차/통신-로그-기록-설계안.md`, `design/storyboard_tools/*`, `design/CHANGELOG.md`, `design/README.md`, drawio, 다른 `docs/superpowers/plans/*`, `reports/로그_수집_서버/`, `docs/기능_목록/기능_목록.csv`.
- DB 비밀번호 파일(`~/.pgpass`, `design/db/secrets/` 등)은 열지 않는다.
- 커밋: 파일을 경로로 하나씩 `git add`(`git add -A` · `.` 금지), bare `git stash` 금지, push · PR 금지. 커밋 직전 훅이 요청하면 decision-scout(문서 · 명세를 고치는 커밋은 spec-reviewer도)를 돌리고 `[사용자 결정 필요]`가 있으면 멈춰 보고, 없으면 `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark`를 따로 실행한 뒤 커밋. 커밋 메시지 끝 줄 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- 시험 명령(worktree 뿌리에서): `source /opt/ros/jazzy/setup.bash && source /home/ane/dev_ws/roscamp-repo-2/install/setup.bash && PYTHONPATH=$PWD/pc/fleet_core:$PYTHONPATH IFP_PG_DSN=service=ifp_test_admin ~/venv/iponic/bin/python -m pytest pc/service_bridge/test -q`. 시작 기준 466 passed, 9 skipped.

## Review Focus

1. 모르는 건(`trip_id`가 DB에 없음)에 옛 세대 번호로 온 보고: 세대 막기가 먼저라 `STALE_EPOCH`(NOT_FOUND 아님), 알림 `trip_id`는 비움. → Task 3 `test_unknown_trip_with_stale_epoch_is_stale_not_not_found`
2. `Hello`가 세션 줄을 잠근 채 커밋하는 동안 온 목록 요청: REPEATABLE READ 직렬화 실패(40001)가 나도 `DB_ERROR`가 아니라 다시 시도해 `INVALID_REQUEST`로 답하고, 옛 세대에 목록을 주지 않는다. → Task 1 `test_list_waits_for_uncommitted_hello_then_rejects_old_epoch`
3. 한 주문 안에 배정됨 건과 로봇 없는 일시 중지 건이 함께 있을 때: 배정됨만 되돌리고 일시 중지는 그대로, 주문 요약은 두 건을 모두 보고 다시 셈한다. → Task 2 `test_restart_in_order_with_parked_pause_recomputes_with_both`
4. 대역의 "응답 없음" 목록 요청이 걸려 있는 동안에도 `hello` · `report_trip` 요청은 바로 답한다. → Task 4 `test_no_reply_list_does_not_block_other_servers`
5. 되돌린 건을 새 fleet이 새 세대 번호와 다른 Pode로 다시 배정: `(새 epoch, 1)` ASSIGNED 보고가 APPLIED. → Task 2 `test_reverted_trip_can_be_assigned_again_in_new_epoch`

---

### Task 1: `list_open_trips` 목록 함수와 서버

**Files:**
- Modify: `pc/service_bridge/service_bridge/core/retry.py` (`_RETRYABLE`, 주석 · docstring)
- Modify: `pc/service_bridge/service_bridge/core/board_trips.py` (입구 함수 추가, `_read`는 그대로 함께 씀)
- Modify: `pc/service_bridge/service_bridge/ros/bridge_node.py` (서버 한 줄, 콜백)
- Create: `pc/service_bridge/test/test_retry.py`
- Test: `pc/service_bridge/test/test_board_trips.py`, `pc/service_bridge/test/test_bridge_node.py`

**Interfaces:**
- Produces: `list_open_trips(pool: ConnectionPool, epoch: int, deadline: float) -> BoardTripsOut` (`core/board_trips.py`). 불일치는 `BoardTripsOut(False, [], "INVALID_REQUEST")`, DB 오류는 `BoardTripsOut(False, [], "DB_ERROR")`.
- Produces: node 값은 새로 두지 않고 `from service_bridge.core.hello import NODE`를 쓴다(`hello.py`는 `board_trips.py`를 가져가지 않아 순환이 없다). Task 3도 같은 출처를 쓴다.
- Produces: `retry._RETRYABLE`에 `errors.SerializationFailure`(40001) 추가. Task 3도 이 동작에 기댄다.

- [ ] **Step 1: 실패하는 시험 쓰기**

`test/test_retry.py` (DB 없이, 가짜 풀):

```python
def test_run_tx_retries_serialization_failure_once():
    # 첫 호출은 errors.SerializationFailure, 두 번째는 "ok" → run_tx가 "ok", fn 호출 2번
def test_run_tx_raises_second_serialization_failure():
    # 두 번 다 SerializationFailure → pytest.raises(errors.SerializationFailure)
```

가짜 풀은 `connection()`이 `contextlib.nullcontext(object())`를 돌려주는 객체면 된다.

`test/test_board_trips.py`에 더한다(`from service_bridge.core.hello import apply_hello`, `HelloIn`, `from conftest import _dsn`):

```python
def test_open_trips_match_board_trips_when_epoch_matches(pool, conn, seeded):
    # Hello b1 → epoch 1, 건 둘(하나는 record_ack). list_open_trips(pool, 1, D)
    assert out.accepted is True and out.reason == ""
    assert out.trips == list_board_trips(pool, _deadline()).trips

@pytest.mark.parametrize("asked", [0, 2])
def test_open_trips_reject_other_epoch(pool, conn, seeded, log_of, asked):
    # Hello b1 → epoch 1, 건 하나
    assert out == BoardTripsOut(False, [], "INVALID_REQUEST")
    # WARN 한 줄(logger "service_bridge.core.board_trips"), 메시지에 str(asked)와 "1"

def test_open_trips_reject_without_session(pool, conn, seeded, log_of):
    # Hello 없음, list_open_trips(pool, 1, D)
    assert out == BoardTripsOut(False, [], "INVALID_REQUEST")
    # WARN 메시지에 "없음"

def test_hello_waits_for_list_that_holds_the_session(pool, conn, seeded, test_db, monkeypatch):
    # Hello b1 → 1. board_trips._read를 감싸 Event를 기다리게 한 뒤 스레드로 list_open_trips(pool, 1, D)
    # _read에 들어온 것을 확인한 뒤 다른 스레드로 apply_hello(HelloIn("fleet","b2"))
    # 0.5초 뒤에도 Hello 스레드가 끝나지 않음 → Event 풀기
    # 목록은 accepted=True(epoch 1의 목록), Hello는 HelloOut(True, 2)

def test_list_waits_for_uncommitted_hello_then_rejects_old_epoch(pool, conn, seeded, test_db):
    # Hello b1 → 1. 따로 연 연결(psycopg.connect(_dsn(test_db)), 트랜잭션)에서
    #   SELECT ... FROM bridge_session WHERE node='fleet' FOR UPDATE; UPDATE ... SET epoch = 2
    # 스레드로 list_open_trips(pool, 1, 넉넉한 deadline) → 0.5초 뒤에도 안 끝남 → 연결 커밋
    assert out == BoardTripsOut(False, [], "INVALID_REQUEST")   # DB_ERROR가 아님
```

`test/test_bridge_node.py`에 `test_list_open_trips_server_answers_after_db`: 기존 `test_list_board_trips_server_answers_after_db`와 같은 틀로, Hello 서버를 먼저 불러 epoch를 받고 `/bridge/list_open_trips`를 그 epoch로 부르면 `accepted=True`와 건 목록, `epoch + 1`로 부르면 `accepted=False`, `reason == "INVALID_REQUEST"`, `trips == []`.

- [ ] **Step 2: 실패 확인**

Run: 시험 명령 끝에 `pc/service_bridge/test/test_retry.py pc/service_bridge/test/test_board_trips.py pc/service_bridge/test/test_bridge_node.py -q`
Expected: `ImportError: cannot import name 'list_open_trips'`와 retry 시험 FAIL.

- [ ] **Step 3: 구현**

- `retry.py`: `_RETRYABLE = (errors.DeadlockDetected, errors.LockNotAvailable, errors.SerializationFailure)`. 주석과 docstring에 40001을 더하고 까닭 한 줄: REPEATABLE READ인 목록 트랜잭션이 `FOR SHARE`로 기다린 줄을 `Hello`가 바꿔 커밋하면 40001이 나고, 처음부터 다시 하면 새 번호를 본다. 지금 REPEATABLE READ는 `_read`뿐이라 다른 트랜잭션에는 영향이 없다.
- `board_trips.py`:
  - `list_open_trips(pool, epoch, deadline) -> BoardTripsOut`. `run_tx_guarded`와 `on_error`(ERROR 로그 + `DB_ERROR`)는 `list_board_trips`와 같은 틀.
  - 트랜잭션 함수 순서: `SET TRANSACTION ISOLATION LEVEL REPEATABLE READ` → `SELECT epoch FROM bridge_session WHERE node = %s FOR SHARE` → 없거나 다르면 `BoardTripsOut(False, [], "INVALID_REQUEST")` → 같으면 `BoardTripsOut(True, <_read 결과>)`. `_read` 안의 `SET TRANSACTION`을 함께 쓰려면 `_read`에서 그 문장을 빼 두 입구가 각자 맨 앞에서 실행하게 나눈다(`list_board_trips` 동작은 같게).
  - WARN 로그는 트랜잭션이 끝난 뒤 입구에서 한 번만: `"list_open_trips 거절: 받은 epoch %d, 지금 epoch %s (INVALID_REQUEST)"`, 세션이 없으면 지금 번호 자리에 `"없음"`. 지금 번호는 트랜잭션 함수가 밖으로 넘긴다(`hello.py`의 `kind` 목록처럼).
  - 모듈 머리 주석에 fleet 목록도 이 파일이 맡는다고 한 줄.
- `bridge_node.py`: `self._services`에 `ListOpenTrips`, `self._contract.name("list_open_trips")`, `self._on_list_open_trips`, `MutuallyExclusiveCallbackGroup()` 줄을 `list_board_trips` 줄 앞에 더하고 주석 "fleet이 재시작 뒤 세대 번호로 부른다 (C-01, IR-71)". 콜백은 `_on_list_board_trips`와 같은 틀에 `request.epoch`를 넘기고, 예외 로그는 `f"list_open_trips 처리 중 예외: epoch={request.epoch}\n..."`, 답은 `DB_ERROR`. `_on_list_board_trips`의 "request.epoch는 보지 않는다(central은 0)" 주석은 그대로.

- [ ] **Step 4: 통과 확인**

Run: Step 2와 같은 명령
Expected: 모두 PASS. 이어서 전체 시험 명령 → 실패 0.

- [ ] **Step 5: 커밋**

```bash
git add pc/service_bridge/service_bridge/core/retry.py pc/service_bridge/service_bridge/core/board_trips.py pc/service_bridge/service_bridge/ros/bridge_node.py pc/service_bridge/test/test_retry.py pc/service_bridge/test/test_board_trips.py pc/service_bridge/test/test_bridge_node.py
git commit -m "feat(bridge): fleet용 list_open_trips 서버 — 세대 번호 확인 (C-01)"
```

---

### Task 2: `Hello` 재시작 처리를 상태별로

**Files:**
- Modify: `pc/service_bridge/service_bridge/core/hello.py` (`_hold_active`, 모듈 머리 주석)
- Test: `pc/service_bridge/test/test_hello.py`

**Interfaces:**
- Consumes: 없음(Task 1과 독립).
- Produces: `_hold_active(conn, epoch) -> None` 이름과 호출 자리(첫 세션 · 새 `boot_id`)는 그대로. 함수를 갈래로 나눌지 작은 함수로 나눌지는 짓는 사람이 정한다.

- [ ] **Step 1: 실패하는 시험 쓰기**

`test_hello.py`에 더하거나 고친다(`rep`의 robot_id는 "pode1"; 로봇 없는 일시 중지는 `conn.execute("UPDATE trip SET status='FILLING_PAUSE', robot_id=NULL, report_epoch=1, report_n=5 WHERE trip_id=%s")`로 만든다):

```python
@pytest.mark.parametrize("first", [True, False])   # 첫 세션 / 새 boot_id 두 경우
def test_restart_reverts_assigned_to_received(pool, conn, seeded, first):
    # first면 Hello 전에 건을 ASSIGNED(robot pode1)로 SQL로 두고 Hello b1 → 1
    # 아니면 Hello b1, 보고 (1,1) ASSIGNED, Hello b2 → 2
    assert trip_state(conn, t)[:3] == ("RECEIVED", epoch, 0)
    assert robot_id 칸 IS NULL
    # 마지막 이력: ("ASSIGNED", "RECEIVED", "FLEET_RESTART", "SYSTEM", "pode1")
    assert order_status(conn, t) == "RECEIVED"
    assert trip_dispatch 줄 수가 Hello 전과 같음

def test_restart_keeps_parked_pause_untouched(pool, conn, seeded):
    # Hello b1, 건을 로봇 없는 FILLING_PAUSE (1,5)로, 이력 개수 기록, Hello b2
    assert trip_state(conn, t)[:3] == ("FILLING_PAUSE", 1, 5) and robot_id IS NULL
    assert 이력 개수 그대로

@pytest.mark.parametrize("status", ["FILLING", "FILLING_PAUSE", "TRANSPORTING"])
def test_restart_holds_working_trips(pool, conn, seeded, status):
    # robot pode1인 건을 status로, Hello b2 → ("HELD", 2, 0), 이력 (status, "HELD", "FLEET_RESTART", "SYSTEM", "pode1")

def test_restart_in_order_with_parked_pause_recomputes_with_both(pool, conn, seeded):
    # 한 주문에 운반 건 둘: insert_trip으로 두 건짜리 주문을 만들거나 같은 order_id로 두 번째 trip을 넣는다
    # 하나 ASSIGNED(pode1), 하나 로봇 없는 FILLING_PAUSE. Hello b2
    # → 첫 건 RECEIVED, 둘째 FILLING_PAUSE 그대로
    assert order_status(conn, a) == transitions.order_summary(["RECEIVED", "FILLING_PAUSE"])

def test_restart_mixed_order_assigned_and_transporting(pool, conn, seeded):
    # 한 주문에 ASSIGNED 하나 + TRANSPORTING 하나 → RECEIVED · HELD
    assert order_status(conn, a) == transitions.order_summary(["RECEIVED", "HELD"])

def test_reverted_trip_old_epoch_report_is_duplicate(pool, conn, seeded):
    # 되돌린 건에 (1, 9) SHIPPED → ReportOut(True, "DUPLICATE"), 건 RECEIVED 그대로
    # (Task 3 뒤에는 이 보고가 STALE_EPOCH가 된다 — Task 3이 이 시험의 기대값을 바꾼다)

def test_reverted_trip_can_be_assigned_again_in_new_epoch(pool, conn, seeded):
    # 되돌린 건에 ReportIn(..., epoch=2, n=1, status="ASSIGNED", robot_id="pode2") → APPLIED
    assert trip_state(conn, t)[:3] == ("ASSIGNED", 2, 1)

def test_restart_logs_counts_by_kind(pool, conn, seeded, log_of):
    # 보류 1 · 되돌림 1 · 재배정 대기 1이 있을 때 Hello b2
    # WARN 기록 셋: "보류 1개", "접수됨으로 되돌림 1개", "재배정 대기 유지 1개", 모두 "epoch 2"
    # 아무 건도 없으면 WARN 0
```

기존 `test_restart_holds_active_and_filters_old_epoch`는 ASSIGNED를 거쳐 TRANSPORTING인 t1을 보류하므로 그대로 통과해야 한다. `test_order_that_turns_active_between_queries_is_locked_and_held`는 t1 · t2가 ASSIGNED라 이제 RECEIVED가 기대값이다. 이름을 `..._is_locked_and_reverted`로 바꾸고 기대값을 `("RECEIVED", 2, 0)`, 주문 RECEIVED로 고친다(잠금 다시 읽기 동작을 지키는 시험이라는 뜻은 그대로).

- [ ] **Step 2: 실패 확인**

Run: 시험 명령 끝에 `pc/service_bridge/test/test_hello.py -q`
Expected: 되돌림 · 재배정 대기 · 로그 시험 FAIL(지금은 모두 HELD).

- [ ] **Step 3: 구현**

`hello.py`의 `_hold_active`:
- 후보 조건: `status = ANY(ACTIVE) AND NOT (status = 'FILLING_PAUSE' AND robot_id IS NULL)`. 주문 다시 읽기 반복 · `trip_id` 순 `FOR UPDATE`에 같은 조건.
- ASSIGNED: `UPDATE trip SET status = 'RECEIVED', robot_id = NULL, report_epoch = %s, report_n = 0`, 이력 `(order_id, trip_id, 'ASSIGNED', 'RECEIVED', 'FLEET_RESTART', <원래 robot_id>, 'SYSTEM')`.
- 나머지: 지금 UPDATE · 이력 그대로.
- 재배정 대기 유지 수 k는 잠그지 않는 `SELECT count(*)`로 센다(로그용, 같은 트랜잭션).
- 로그: 수가 0이 아닌 것만 WARN 한 줄씩. 문구 `"fleet 재시작: 진행 중 운반 건 %d개를 보류 (epoch %d)"`(지금 문구 유지), `"fleet 재시작: 배정됨 운반 건 %d개를 접수됨으로 되돌림 (epoch %d)"`, `"fleet 재시작: 재배정 대기 운반 건 %d개는 그대로 (epoch %d)"`.
- docstring · 모듈 머리 주석을 F-14 ① · 재배정 대기 유지로 고친다("진행 중 운반 건 보류" → "재시작 처리").

- [ ] **Step 4: 통과 확인**

Run: Step 2 명령 → PASS. 전체 시험 명령 → 실패 0 (`test_board_trips.py`의 보류 시험 · C-08 Hello 로그 시험 포함).

- [ ] **Step 5: 커밋**

```bash
git add pc/service_bridge/service_bridge/core/hello.py pc/service_bridge/test/test_hello.py
git commit -m "feat(bridge): fleet 재시작 Hello — 배정됨은 접수됨으로, 재배정 대기는 그대로 (C-01, F-14 ①)"
```

---

### Task 3: `ReportTrip` 세대 막기

**Files:**
- Modify: `pc/service_bridge/service_bridge/core/reports.py` (`_apply` 맨 앞, `_late` docstring, 잠금 순서 주석)
- Modify (주석만): `pc/service_bridge/service_bridge/core/stock.py`, `pc/service_bridge/service_bridge/core/intake.py` — 잠금 순서를 적은 주석에 "보고 트랜잭션은 그 앞에 `bridge_session`을 공유로 잡는다(C-01)" 한 줄. 이 두 트랜잭션은 `bridge_session`을 잡지 않으므로 코드는 그대로.
- Test: `pc/service_bridge/test/test_reports.py`, `pc/service_bridge/test/test_hello.py`

**Interfaces:**
- Consumes: Task 1의 `_RETRYABLE`(보고는 READ COMMITTED라 40001이 나지 않지만 같은 재시도 규칙을 씀), Task 2의 되돌림 동작(되돌린 건 시험).
- Produces: `ReportOut(True, "LATE_REPORT", "STALE_EPOCH")`. 이후 문서 Task가 이 사유 문자열을 쓴다.

- [ ] **Step 1: 실패하는 시험 쓰기**

`test_reports.py`의 기존 시험이 Hello 없이 보고를 보내는지 먼저 본다. 세션이 없으면 이제 모두 `STALE_EPOCH`가 되므로, 보고를 보내는 기존 시험이 세션을 갖게 모듈 픽스처를 둔다: `@pytest.fixture(autouse=True)`로 `bridge_session`에 `('fleet', 1, 'b-test')`를 넣는 `session` 픽스처(번호 1을 쓰는 시험이 대부분이면 1, 다른 번호를 쓰는 시험은 그 번호로 UPDATE). `apply_report`나 `/bridge/report_trip`을 부르는 다른 시험(`test_stock.py` · `test_bridge_node.py` · `test_hello.py`)도 같은 까닭으로 Hello나 세션 줄이 먼저 있게 고친다. 대역 시험(`test_board_trips_stub.py`)은 대역에 세대 막기가 없어 그대로다. `tools/fake_fleet.py`는 Hello 뒤 받은 번호로만 보고하므로 고칠 것이 없다.

새 시험(`test_reports.py`):

```python
@pytest.mark.parametrize("epoch", [1, 3])          # 세션 epoch는 2
def test_other_epoch_report_changes_nothing(pool, conn, seeded, epoch):
    # 건 하나, 상태 · 번호 · 이력 수 기록
    assert apply_report(pool, rep(t, epoch, 1, "ASSIGNED"), D()) == ReportOut(True, "LATE_REPORT", "STALE_EPOCH")
    # 상태 · 번호 · 이력 수 그대로, alert 줄 하나: code 'LATE_REPORT', event_id f"LATE:{t}:{epoch}:1",
    #   trip_id == t, detail->>'late_reason' == 'STALE_EPOCH'

def test_report_without_session_is_stale(pool, conn, seeded):
    # bridge_session 비움 → (1,1) ASSIGNED → ReportOut(True, "LATE_REPORT", "STALE_EPOCH")

def test_unknown_trip_with_stale_epoch_is_stale_not_not_found(pool, conn, seeded):
    # 세션 epoch 2, trip_id "T-NOPE", epoch 1 → reason "STALE_EPOCH", alert.trip_id IS NULL

def test_parked_pause_ignores_bigger_old_epoch_number(pool, conn, seeded):
    # 세션 epoch 2, 건은 로봇 없는 FILLING_PAUSE (1, 5) → (1, 9) TRANSPORTING → STALE_EPOCH, 건 그대로

def test_current_epoch_rules_unchanged(pool, conn, seeded):
    # 세션 epoch 2: (2,1) ASSIGNED APPLIED, (2,1) 다시 DUPLICATE, 값이 틀린 (2,2) → INVALID_REPORT
```

`test_hello.py`의 `test_reverted_trip_old_epoch_report_is_duplicate`를 `test_reverted_trip_old_epoch_final_report_is_stale`로 바꾼다: 되돌린 건에 (1, 9) SHIPPED → `ReportOut(True, "LATE_REPORT", "STALE_EPOCH")`, 건 RECEIVED 그대로. `test_restart_holds_active_and_filters_old_epoch`의 `rep(t1, 1, 9, "SHIPPED")` 기대값도 같은 까닭으로 `ReportOut(True, "LATE_REPORT", "STALE_EPOCH")`로 고친다.

- [ ] **Step 2: 실패 확인**

Run: 시험 명령 끝에 `pc/service_bridge/test/test_reports.py pc/service_bridge/test/test_hello.py -q`
Expected: 새 시험 FAIL(지금은 DUPLICATE · APPLIED · NOT_FOUND).

- [ ] **Step 3: 구현**

`reports.py` `_apply`:
- 맨 앞(order_id 찾기보다 먼저): `SELECT epoch FROM bridge_session WHERE node = %s FOR SHARE`(`NODE`는 `core.hello`에서, Task 1과 같은 출처).
- 그다음 지금의 order_id 찾기. 세션이 없거나 `rep.epoch != 지금 epoch`면 `return _late(conn, rep, order_id 또는 None, "STALE_EPOCH")`. 이 판정은 NOT_FOUND보다 앞이다.
- 이후 7001 공유 → orders → trip → 번호 비교 … 그대로. 2번 주석을 "잠금 순서 (SB-05): bridge_session 공유 → 7001 공유 → orders → trip"으로.
- `_late` docstring의 why 목록에 `STALE_EPOCH(지금 세대가 아닌 보고, C-01)`를 더한다.
- `apply_report`의 WARN 로그는 그대로 쓴다(`out.reason`이 `STALE_EPOCH`로 찍힘).

- [ ] **Step 4: 통과 확인**

Run: 전체 시험 명령 → 실패 0. 이어서 fleet 보고 대기열이 사유와 상관없이 끝 보고 `LATE_REPORT`를 central에 보내지 않는지 확인:
`source /opt/ros/jazzy/setup.bash && source /home/ane/dev_ws/roscamp-repo-2/install/setup.bash && ~/venv/iponic/bin/python -m pytest pc/fleet_manager/test/test_report_queue.py -q -k "late_report_is_not_sent_to_central"` → PASS (fleet 코드는 고치지 않음).

- [ ] **Step 5: 커밋**

```bash
git add pc/service_bridge/service_bridge/core/reports.py pc/service_bridge/service_bridge/core/stock.py pc/service_bridge/service_bridge/core/intake.py pc/service_bridge/test/test_reports.py pc/service_bridge/test/test_hello.py pc/service_bridge/test/test_stock.py pc/service_bridge/test/test_bridge_node.py
git commit -m "feat(bridge): ReportTrip 세대 막기 — 다른 세대 보고는 LATE_REPORT(STALE_EPOCH) (C-01)"
```

---

### Task 4: 대역 `list_open_trips`와 시험 옵션

**Files:**
- Modify: `pc/service_bridge/service_bridge/tools/board_trips_stub.py`
- Test: `pc/service_bridge/test/test_board_trips_stub.py`

**Interfaces:**
- Consumes: 없음(DB · psycopg를 쓰지 않는 대역. `test_stub_does_not_import_psycopg` 유지).
- Produces: `BoardTripsStub(trips, run_mode="RUN", mode="TEST", *, open_trips=None, list_delay=0.0, list_reject=0, list_no_reply=False, list_wrong_epoch=False, **kwargs)`. `open_trips`가 None이면 `trips`를 돌려준다(진짜 브리지는 두 목록 내용이 같음).
- Produces: CLI `--open-trips FILE`, `--list-delay SEC`(float, 기본 0), `--list-reject N`(int, 기본 0), `--list-no-reply`, `--list-wrong-epoch`.

- [ ] **Step 1: 실패하는 시험 쓰기**

`test_board_trips_stub.py`(기존 `stub_env` · `call` · `hello` 틀, `make(trips_file, **kw)`):

```python
def test_open_trips_with_current_epoch(stub_env, tmp_path):
    # --trips 파일 T-1, open_trips 파일 T-9 (make(trips_f, open_trips=load_trips(open_f)))
    # hello b1 → 1, /bridge/list_open_trips epoch=1 → accepted, [T-9]
    # /bridge/list_board_trips → [T-1] (central용은 그대로)

def test_open_trips_default_to_board_trips(stub_env, tmp_path):
    # open_trips 없이 T-1 → list_open_trips epoch=1 → [T-1]

@pytest.mark.parametrize("epoch", [0, 2])
def test_open_trips_reject_other_epoch(stub_env, epoch):
    # hello b1 → 1, epoch로 부르면 accepted False, reason INVALID_REQUEST, trips []

def test_open_trips_wrong_epoch_option(stub_env):
    # list_wrong_epoch=True, hello b1 → 1, epoch=1이어도 INVALID_REQUEST

def test_open_trips_reject_n_times(stub_env):
    # list_reject=2: 처음 둘 (False, "DB_ERROR"), 셋째 accepted True

def test_open_trips_delay(stub_env):
    # list_delay=1.0: 답이 오기까지 0.9초 이상

def test_no_reply_list_does_not_block_other_servers(stub_env):
    # list_no_reply=True: list_open_trips 요청을 call_async로 보내고 1.5초 동안 답 없음 확인
    # 그동안 hello · report_trip 호출은 call(..., timeout=2.0)로 바로 답함

def test_stub_cli_list_options():
    # main()의 parser가 다섯 옵션을 받는지: 기존 CLI 시험(test_stub_cli_rejects_unknown_mode)과 같은 방식
```

- [ ] **Step 2: 실패 확인**

Run: 시험 명령 끝에 `pc/service_bridge/test/test_board_trips_stub.py -q`
Expected: 새 시험 FAIL(`/bridge/list_open_trips` 서버 없음 · 인자 없음).

- [ ] **Step 3: 구현**

- 서버: `self.create_service(ListOpenTrips, contract.name("list_open_trips"), self._on_list_open)`. 시작 로그 문구에 `list_open_trips`와 켠 옵션을 더한다.
- 콜백은 `async def _on_list_open(self, request, response)`. 실행기 스레드를 막지 않으려고 기다림은 rclpy `Future`로 한다:
  - 응답 없음: 아무도 채우지 않는 `rclpy.task.Future()`를 `await`(답을 보내지 않음, 실행기는 다른 콜백을 계속 처리).
  - 지연: `Future`를 만들고 `list_delay`초 뒤 한 번 도는 타이머가 `set_result(None)` 후 타이머를 `cancel` · `destroy_timer`, 그 `Future`를 `await`.
- 판정 순서(지연 뒤): `list_reject`가 남았으면 하나 줄이고 `DB_ERROR` → `list_wrong_epoch`거나 `request.epoch != self._epoch`(Hello 전이면 0이라 늘 불일치)면 `INVALID_REQUEST` → 아니면 `open_trips` 목록. 거절 · 불일치 때 `trips`는 빈 목록. 불일치면 진짜 브리지처럼 WARN 한 줄에 두 번호.
- `main()`: 다섯 인자를 받아 `BoardTripsStub`에 넘긴다. `--open-trips`는 `load_trips`로 읽는다. 실행기는 그대로 `SingleThreadedExecutor`.

- [ ] **Step 4: 통과 확인**

Run: Step 2 명령 → PASS. 전체 시험 명령 → 실패 0.

- [ ] **Step 5: 커밋**

```bash
git add pc/service_bridge/service_bridge/tools/board_trips_stub.py pc/service_bridge/test/test_board_trips_stub.py
git commit -m "feat(stub): 브리지 대역 list_open_trips와 fleet 복구 시험 옵션 (C-01)"
```

---

### Task 5: 설계 문서 · 결정 기록

**Files (각 파일의 판 · 고침 이력 줄도 함께 올린다):**
- Modify: `docs/설계/인터페이스_명세.md`
- Modify: `docs/설계/통신_규칙.md`
- Modify: `docs/설계/서비스_브리지_기술_조사.md`
- Modify: `docs/설계/주문_흐름_1차_인터페이스.md`
- Modify: `docs/superpowers/specs/2026-11-18-order-db-design.md`
- Modify: `docs/설계/설계_검토_사항.md`
- Modify: `docs/설계/백엔드_검토_목록.md`
- Modify: `pc/service_bridge/README.md`

**Interfaces:**
- Consumes: Task 1~4의 동작과 이름(`list_open_trips`, `STALE_EPOCH`, 대역 옵션 다섯).

행 번호는 설계를 쓸 때(2026-12-10)의 위치다. 줄이 밀렸으면 같은 문구를 찾아 고친다.

- [ ] **Step 1: 인터페이스 명세 · 통신 규칙**

- 명세 170행 `list_open_trips` 줄: 세대 번호 확인, 불일치(번호 0 · 세션 없음 포함)는 `accepted=false` · `INVALID_REQUEST` · 빈 목록, 두 번호는 브리지 로그. 346행 주석 같게. 648행 "fleet 재시작" 흐름: 배정됨 → 접수됨(다시 배정), 로봇 없는 담기 일시 중지 그대로, 담는 중 · 로봇 있는 일시 중지 · 운반 중 → `HELD(FLEET_RESTART)`, 버튼 처리는 `force_ship` · `requeue_trip` · `force_partial`(② · ④ 묶음). 375 · 376행 `ReportTrip` 답 주석과 89행 "보고 반영" 값 목록에 `STALE_EPOCH`(다른 세대 보고, `LATE_REPORT`의 까닭).
- 통신 규칙 IR-71: "직전 epoch에서 진행 중이던 운반 건을 보류로 쓴다"를 F-14대로. IR-24: 세대 막기 한 줄과 판정 순서(세대 막기 → 번호 비교 → 값 검사 → 전이 검사).

- [ ] **Step 2: 서비스 브리지 기술 조사 · 주문 흐름 · DB 설계**

- 기술 조사 7장 SB-01에 확정 항목 변경 줄(2026-12-10, 사용자 결정: 세대 막기. `LATE_REPORT`가 "더 큰 번호의 허용되지 않는 전이"에서 "다른 세대의 보고"까지 넓어짐). SB-01 줄의 정의 칸 문구도 같이 고쳐 변경 줄과 어긋나지 않게 한다. IR-24 본문의 "허용되지 않는 전이만 LATE_REPORT" 문구도 Step 1에서 같게. SB-05 잠금 순서 맨 앞에 `bridge_session`(보고는 공유, `Hello`는 배타). 4.2 표(151 · 162행)와 "7001 맨 앞" 설명(169 · 217행)을 같게.
- 주문 흐름 1차 F-08 결과 줄(134행) · 규칙 줄(349행)에 세대 막기 한 줄.
- order-db 설계 5절 보고 판정 · 잠금 순서에 세대 막기와 `bridge_session` 공유 잠금, 4.15 `bridge_session` 설명에 "보고 · fleet 목록이 공유로 읽음", 머리 고침 이력. `design/db/order_db.sql` 주석은 그대로.

- [ ] **Step 3: 결정 기록 · 검토 목록 · README**

- 설계 검토 사항 Q-04 → 결정(2026-12-10): F-14 상태별 처리, 재시작 보류의 0개는 [접수됨으로 되돌림](H-6 재배정 대기의 예외), 배정됨 자동 되돌림의 알려진 위험(설계 5-2)과 운영 처리(F-18 확인 대기 → 바구니 상품을 선반으로 → [다시 투입], 원래 Pode는 이력 ASSIGNED → RECEIVED 줄의 `robot_id`), 보류 직전 상태는 `status_history`의 마지막 `to_status='HELD' AND reason='FLEET_RESTART'` 줄의 `from_status`. Q-17 → 결정 "끄지 않음"(복구 중 명령은 주문 코어가 `NOT_READY`, 처리는 ② 묶음). Q-29에 한 줄(끝 보고가 `STALE_EPOCH`를 받아 central에 가지 않는 것도 "DB와 central 주문판 어긋남"의 한 경로, 상태는 열림 그대로). 요약 표 · 판 · 이력.
- 백엔드 검토 목록: Q-04 · Q-17 줄과 "다음 주 논의" 줄을 위 결정과 같게. IR-24 · SB-01 줄(189행), SB-05 줄(231행), "SB-01 확정 그대로 따른다"(102행)에 세대 막기.
- `pc/service_bridge/README.md`: 서버 표에 `/bridge/list_open_trips`(fleet용, 세대 번호 확인), 대역 절에 `--open-trips` · `--list-delay` · `--list-reject` · `--list-no-reply` · `--list-wrong-epoch` 설명과 예시 한 줄씩, 보고 판정에 `STALE_EPOCH`.

- [ ] **Step 4: 확인**

Run: `grep -n "STALE_EPOCH" docs/설계/인터페이스_명세.md docs/설계/통신_규칙.md docs/설계/서비스_브리지_기술_조사.md docs/설계/주문_흐름_1차_인터페이스.md docs/superpowers/specs/2026-11-18-order-db-design.md docs/설계/설계_검토_사항.md docs/설계/백엔드_검토_목록.md pc/service_bridge/README.md`
Expected: 파일마다 한 줄 이상. `git diff --stat`에 `interfaces/` · 로드맵 · 위 "고치지 않는 파일"이 없음.

- [ ] **Step 5: 커밋**

decision-scout와 spec-reviewer(명세 · DB 설계를 고치므로)를 돌리고 `[사용자 결정 필요]`가 있으면 멈춰 보고한다.

```bash
git add "docs/설계/인터페이스_명세.md" "docs/설계/통신_규칙.md" "docs/설계/서비스_브리지_기술_조사.md" "docs/설계/주문_흐름_1차_인터페이스.md" docs/superpowers/specs/2026-11-18-order-db-design.md "docs/설계/설계_검토_사항.md" "docs/설계/백엔드_검토_목록.md" pc/service_bridge/README.md
git commit -m "docs(c01): list_open_trips · F-14 Hello · 세대 막기를 명세 · IR-24/71 · SB-01/05 · Q-04/17/29에 반영"
```

---

### Task 6: fleet 개발 요청 15판

**Files:**
- Modify: `reports/스프린트_6회차/개발요청_fleet_시험모드_재시작복구_2026-12-07_사람용.md`
- Modify: `reports/스프린트_6회차/개발요청_fleet_시험모드_재시작복구_2026-12-07_AI용.md`

**Interfaces:**
- Consumes: Task 1~4의 동작, Task 5의 결정 문구(같은 말로).

- [ ] **Step 1: 두 문서를 같은 내용으로 고친다**

- 4장 "브리지 목록 서버"의 `detail` 문구 → "불일치 때 두 번호는 답이 아니라 브리지 로그에 남는다(`ListOpenTrips` 답에 `detail` 칸이 없음)".
- RQ-F1 2번 "진행 중이던 운반 건을 `HELD`로" → F-14 상태별(배정됨 → 접수됨, 로봇 없는 담기 일시 중지 그대로, 나머지 `HELD(FLEET_RESTART)`).
- 새 줄: `ReportTrip` 답에 `LATE_REPORT` 사유 `STALE_EPOCH`가 생김(지금 세대가 아닌 보고). 끝 보고면 지금 규칙대로 central에 보내지 않는다. fleet이 고칠 것은 없음.
- 알려진 한계 한 줄: 옛 fleet 프로세스가 남는 경우(브리지는 옛 fleet의 로봇 명령을 막을 수 없고, 보고만 `STALE_EPOCH`로 드러남). R-5 고침(launch 인자 검사를 노드 띄우기 전에)은 fleet 팔 담당 몫임을 다시 적는다.
- 대역 절: `list_open_trips`와 다섯 옵션 이름(Task 4 CLI)으로 "브리지 대역" 시험 방법을 갱신.
- 판을 15판으로, 판 기록에 2026-12-10 한 줄.

- [ ] **Step 2: 확인**

Run: `grep -n "15판\|STALE_EPOCH\|--list-no-reply" "reports/스프린트_6회차/개발요청_fleet_시험모드_재시작복구_2026-12-07_사람용.md" "reports/스프린트_6회차/개발요청_fleet_시험모드_재시작복구_2026-12-07_AI용.md"`
Expected: 두 파일 모두 세 낱말이 나온다.

- [ ] **Step 3: 커밋**

decision-scout를 돌린다(파일 담당자 협의 대상이면 그 결과를 보고에 적는다).

```bash
git add "reports/스프린트_6회차/개발요청_fleet_시험모드_재시작복구_2026-12-07_사람용.md" "reports/스프린트_6회차/개발요청_fleet_시험모드_재시작복구_2026-12-07_AI용.md"
git commit -m "docs(fleet-req): 15판 — list_open_trips 로그 · F-14 Hello · STALE_EPOCH · 대역 옵션 (C-01)"
```
