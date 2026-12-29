# 고래밥(RL 상품) 주문 남은 일 구현 계획

> **기록(2026-12-25 덧붙임):** 이 계획의 Task 1 ~ 4는 PR #122로 구현해 `dev`에 병합했습니다. Task 6(contract 1.12 주석)은 #114의 contract 1.12에 함께 들어갔고, Task 5(함께 확인)는 12-25 모의 통합 시험으로 했습니다(결과는 PR #112 코멘트). 본문은 그때 판(v0.2) 그대로 보관합니다. 이어진 보완은 `reports/스프린트_8회차/보완사항_고래밥_RL_2026-12-25.md`를 봅니다.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

- **판** v0.2 · 2026-12-24(목). Codex 검토 반영(설계 v0.4).

**Goal:** 고래밥(RL 상품, `box_blue`) 주문의 남은 일을 끝냅니다. 그 일은 #106 낮은 등급 항목, RL 알림 화면 글, 관리자 화면 출고 팔 표시(G-6), RL 운영 실행 안내, contract 1.12 주석 묶음입니다.

**Architecture:** 관제 판단은 `pc/fleet_core/fleet_core/orders/stand.py` · `orchestrator.py`의 RL 갈래 안에서만 바꿉니다. 화면은 `common/words.js`의 글만 바꿉니다. G-6은 노드(`fleet_manager_node._arm_rows`)가 RL 운영일 때 `arm_ship` 줄을 `stand_state`로 만듭니다. 새 상태 · 타이머 · 알림 코드 · contract 칸은 없습니다.

**Tech Stack:** Python 3.12(fleet_core 순수 로직, rclpy 노드), pytest, vanilla ES 모듈 + 헤드리스 chromium 화면 시험, ROS 2 Jazzy.

**Spec:** `docs/superpowers/specs/2026-12-24-rl-order-remaining-design.md` v0.4 (아래 "설계")

## Global Constraints

- 작업 브랜치: 최신 `origin/dev`에서 `feat/rl-order-remaining`, 작업 트리 `/home/ane/dev_ws/roscamp-rl-remaining`. #109 · #112(세우기 노드)는 이 계획에 필요하지 않습니다.
- 문서 · 답변 · 주석은 한국어로 씁니다. 화면 글에 내부 이름 · 코드(`arm_ship`, `box_blue`, `RL`, 영문 상태)를 쓰지 않습니다. 기존 버튼 이름([RL 바구니 준비] · [접수됨으로 되돌림])은 화면에 있는 그대로 씁니다.
- 상품 이름은 문서와 화면 글에서 "고래밥"입니다. 코드 · 설정 이름(`box_blue`, `stand_kinds`, `stand_enabled`)은 그대로입니다.
- 관제 동작 변경은 `stand_enabled`가 켜졌을 때의 RL 갈래 안에서만 일어납니다. 일반 상품 주문은 바뀌지 않습니다.
- 알림 코드는 기존 `ARM_ERROR` · `FILL_FAILED`만 씁니다. 브리지 `ALERT_CODES`는 바꾸지 않습니다.
- `REJECTED` 다시 보내기 한도는 더하지 않습니다(설계 4-1 ③, 대원칙).
- 주행 관제 파일(`pc/fleet_manager`)은 주문·운영 관제 담당이 고치고, PR 리뷰어는 박정욱 님(PJW-1)입니다.
- contract 1.12는 주석만 바꿉니다. 칸 · 타입 · 이름은 바꾸지 않습니다. `RobotStatus.charging`은 넣지 않습니다.
- 커밋 꼬리말: `Co-Authored-By: <실제 작업 모델> <noreply@anthropic.com>`. 명세 · `docs/설계` · contract · DB를 바꾸는 커밋은 저장소 커밋 전 검토(decision-scout · spec-reviewer) 뒤 `.claude/hooks/precommit-review.sh --mark`를 거칩니다.
- ROS 시험은 `ci-ros` 라벨 없이 PR 전에 로컬에서 돌립니다: `tools/ci/run_ros_local.sh fleet_manager`. venv를 끈 셸에서 돌립니다(`VIRTUAL_ENV`를 지우고 PATH에서 `venv/iponic`을 뺌). 도메인은 42이고, 6은 쓰지 않습니다.
- 빌드는 `--symlink-install` 없이 합니다.

## Review Focus

1. **일반 운영의 출고 팔 알림이 RL 글로 바뀜.** `arm/jobs.py`가 내는 `arm_ship` `ARM_ERROR`에는 운반 건이 없으므로, 지금 글이 그대로 나와야 합니다(Task 2 시험).
2. **비상정지 취소와 시간 한도가 겹침.** 비상정지 갈래가 시간 한도 거절보다 먼저입니다. 비상정지 중 [강제 종료]의 거절 글은 지금 그대로여야 합니다(Task 1 시험).
3. **`home_pending` 결과의 알림이 두 번 나가거나 빠짐.** `FILL_FAILED`가 나가는 `HELD(ARM_FAULT)`에는 `ARM_ERROR`를 더하지 않고, 비상정지 보류 · PAUSE(`FILL_PAUSED`는 관리자 알림 목록에 없음)에는 더합니다(Task 1 시험).
4. **RL 운영이 아닐 때 `arm_ship` 줄이 `stand_state`로 바뀜.** 일반 운영에서는 가짜 · 실물 출고 팔의 `arm_state` 그대로여야 합니다(Task 3 시험).
5. **`stand_state`가 오래되었는데 표시가 최신처럼 남음.** 1.5 s(`STAND_STALE_S`)가 넘으면 줄의 `fresh`가 거짓이어야 합니다(Task 3 시험).

---

### Task 1: 관제 RL 갈래: 막힘 알림 · 시간 한도 중 강제 종료 거절 (설계 4-1 ① · ②)

**Files:**
- Modify: `pc/fleet_core/fleet_core/orders/stand.py` (`StandFlow.on_result`의 `arm_error`)
- Modify: `pc/fleet_core/fleet_core/orders/orchestrator.py` (`_stand_outcome`, `_stand_abort`)
- Test: `pc/fleet_core/test/test_orders_stand.py`

**Interfaces:**
- Produces: `StandOutcome.arm_error`는 "`home_pending`으로 막힘이 켜졌고 그 결과가 `FILL_FAILED`를 내지 않음"을 뜻합니다. 식은 `home_pending and not (kind == HOLD and trip_reason == HOLD_ARM_FAULT)`입니다(`SHIPPED` · `NOT_STARTED` · `ABORTED` · `PAUSE` · `HOLD(ESTOP)`에서 참). 한도 초과로 HOLD(ARM_FAULT)를 돌려주는 앞 갈래는 거짓 그대로입니다. 알림은 지금처럼 `EventOut("ERROR", "ARM_ERROR", "stand box ended outside HOME", RL_ARM, trip_id)` 하나이고, 그 결과의 보고 · 알림 뒤에 냅니다.
- Produces: 시간 한도로 끝나는 중의 [강제 종료] 거절 = `(False, REJECT_ORDER_STATE, f"{trip_id}: timed out, waiting for the arm answer")`. Task 2의 화면 안내가 이 글의 `"timed out, waiting for the arm answer"` 부분으로 찾습니다.

- [ ] **Step 1: 실패하는 시험을 씁니다** (`test_orders_stand.py`, 기존 `ready` · `sent` · `reports` 도우미 사용)

```python
def events(out):
    return [c for c in out if isinstance(c, EventOut)]

ARM_ERR = EventOut("ERROR", "ARM_ERROR", "stand box ended outside HOME", RL_ARM, "T-5")

def test_not_started_outside_home_alerts_arm_error():
    o, now = ready()
    sent(o, now)
    o.on_stand_result("T-5", 1, False, "LOCK_RELEASED", "PLATE", True)
    out = o.take_output()
    assert events(out) == [ARM_ERR] and reports(out) == []
    now[0] = 10.0
    o.step_stand(now[0])
    now[0] += o.params.arm_retry_wait_s + 1.0     # 첫 step_stand는 다시 보내기 대기 시각만 찍으므로 대기 뒤 한 번 더
    o.step_stand(now[0])
    assert stands(o.take_output()) == []          # 막힘: [RL 바구니 준비] 전까지 다시 보내지 않음

def test_abort_outside_home_alerts_arm_error():
    o, now = ready()
    sent(o, now)
    assert o.on_trip_command("abort_trip", "T-5", {})[0]
    o.take_output()
    o.on_stand_result("T-5", 1, False, "CANCELED", "GRIPPER", True)
    out = o.take_output()
    assert [(c.status, c.end_reason) for c in reports(out)] == [(CANCELED, OPERATOR_ABORT)]
    assert events(out) == [ARM_ERR]

def test_arm_fault_hold_outside_home_adds_no_arm_error():
    o, now = ready()
    sent(o, now)
    o.on_stand_result("T-5", 1, False, "ARM_FAULT", "GRIPPER", True)    # HELD(ARM_FAULT) → FILL_FAILED만
    assert [e.code for e in events(o.take_output())] == ["FILL_FAILED"]

def test_pause_outside_home_alerts_arm_error():
    o, now = ready()
    sent(o, now)
    o.on_stand_result("T-5", 1, False, "PICK_FAILED", "PLATE", True)    # PAUSE: FILL_PAUSED는 관리자 알림이 아님
    assert [e.code for e in events(o.take_output())] == ["FILL_PAUSED", "ARM_ERROR"]

def test_estop_cancel_outside_home_alerts_arm_error():
    # 기존 test_abort_rejected_during_estop_cancel과 같은 방법으로 비상정지 취소를 만든 뒤
    o.on_stand_result("T-5", 1, False, "CANCELED", "GRIPPER", True)
    out = o.take_output()
    assert [(c.status, c.hold_reason) for c in reports(out)] == [(HELD, HOLD_ESTOP)]
    assert events(out) == [ARM_ERR]

def test_abort_rejected_during_timeout_cancel():
    o, now = ready()
    sent(o, now)
    now[0] = o.params.stand_timeout_s
    o.step_stand(now[0])
    assert o.take_output() == [StandCancelCmd("T-5", 1)]
    assert o.on_trip_command("abort_trip", "T-5", {}) == (
        False, "ORDER_STATE", "T-5: timed out, waiting for the arm answer")
    o.on_stand_result("T-5", 1, False, "CANCELED", "PLATE", False)
    assert [(c.status, c.hold_reason) for c in reports(o.take_output())] == [(HELD, HOLD_ARM_FAULT)]
```

필요한 이름(`CANCELED` · `OPERATOR_ABORT` · `HOLD_ARM_FAULT` · `HOLD_ESTOP`)은 파일 머리의 기존 import에 없으면 더합니다. 코어의 설정 속성 이름이 `params`가 아니면 그 이름을 씁니다.

- [ ] **Step 2: 시험이 실패하는지 봅니다**

Run: `source ~/venv/iponic/bin/activate && PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test/test_orders_stand.py -q -k "outside_home or timeout_cancel"`
Expected: `not_started` · `abort` · `pause` · `estop_cancel` · `timeout_cancel` 시험이 FAIL입니다. `test_arm_fault_hold…`와 기존 `test_shipped_outside_home_alerts_arm_error`는 통과합니다(지키는 시험).

- [ ] **Step 3: 고칩니다**
  - `stand.py` `on_result`: 마지막 `return`의 `arm_error`를 위 Interfaces의 식으로 바꿉니다. 한도 초과로 HOLD를 돌려주는 앞 갈래는 그대로입니다.
  - `orchestrator.py` `_stand_outcome`: 모든 갈래에서 `outcome.arm_error`면 그 갈래의 보고 · 알림 뒤에 같은 `EventOut`을 냅니다(`PAUSE`는 일찍 `return`하므로 그 앞, `NOT_STARTED`는 보고 없이 알림만 내고 돌아가며 `_stand_items`를 지우지 않음). 알림 내기는 작은 도우미 하나로 모읍니다.
  - `orchestrator.py` `_stand_abort`: 비상정지 `elif` 다음에 `elif job.timed_out:`로 위 거절을 돌려줍니다.
  - 설계 4-1 ③에 따라 `judge_stand` 위 주석의 판정 순서 설명을 "비상정지 > 강제 종료(결과 모름 제외) > 시간 한도 · 결과 모름 > 나머지"로 맞춥니다.

- [ ] **Step 4: 시험이 통과하는지 봅니다**

Run: `PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test/test_orders_stand.py pc/fleet_core/test/test_orders_estop.py -q`
Expected: 모두 PASS(기존 `test_shipped_outside_home_alerts_arm_error` · `test_abort_rejected_during_estop_cancel` 포함).

- [ ] **Step 5: fleet_core 전체를 돌립니다**

Run: `PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test -q`
Expected: 실패 0(약 10분).

- [ ] **Step 6: 커밋합니다**

```bash
git add pc/fleet_core/fleet_core/orders/stand.py pc/fleet_core/fleet_core/orders/orchestrator.py pc/fleet_core/test/test_orders_stand.py
git commit -m "fix(order): RL 막힘이 켜졌는데 알림이 없던 결과에 ARM_ERROR, 시간 한도 중 강제 종료는 거절"
```

---

### Task 2: 화면 글: 고래밥 알림 · 시간 한도 거절 안내 (설계 4-1 ④ · ②)

**Files:**
- Modify: `pc/service_bridge/service_bridge/web/static/common/words.js` (`alertBodyText`, 거절 안내 표)
- Test: `pc/service_bridge/service_bridge/web/static/test/words.test.js`

**Interfaces:**
- Consumes: Task 1의 거절 글 `"timed out, waiting for the arm answer"`. 알림 객체의 `robot_id` · `trip_id`(스냅샷 `ALERT_JSON_SQL`에 이미 있음).
- Produces: `alertBodyText(alert)`는 `alert.robot_id === "arm_ship"`이고 `alert.trip_id`가 있으며 코드가 `ARM_ERROR` · `FILL_FAILED`이면 아래 고래밥 글을 돌려줍니다. 로봇 이름 머리말("arm_ship의 ")은 붙이지 않습니다.

- [ ] **Step 1: 실패하는 시험을 씁니다**

```js
test("words: 출고 팔 · 운반 건이 있는 알림은 고래밥 복구 순서로 안내", () => {
  const rl = { robot_id: "arm_ship", trip_id: "T-5" };
  eq(alertBodyText({ ...rl, code: "ARM_ERROR" }),
    "출고 팔이 HOME 밖에 멈췄을 수 있습니다. 팔과 고래밥 상자 · 바구니를 확인해 정리하고 팔을 HOME으로 옮긴 뒤 [RL 바구니 준비]를 누르세요.");
  eq(alertBodyText({ ...rl, code: "FILL_FAILED" }),
    "출고 팔이 고래밥을 싣지 못했습니다. 팔과 상자를 확인한 뒤 [접수됨으로 되돌림]으로 다시 받으세요.");
  // 운반 건이 없는 출고 팔 알림(일반 운영의 교환 고장)과 Pode의 담기 실패는 지금 글 그대로
  eq(alertBodyText({ robot_id: "arm_ship", trip_id: null, code: "ARM_ERROR" }),
    "arm_ship의 팔에 고장이 났습니다. 팔을 점검하고 처리를 마친 뒤 [장애 처리 완료]를 누르세요.");
  eq(alertBodyText({ robot_id: "pode1", trip_id: "T-1", code: "FILL_FAILED" }),
    "pode1 · 상품 담기에 실패했습니다. 팔과 바구니를 확인한 뒤 [담기 재개]를 누르세요.");
});
test("words: 시간 한도 중 [강제 종료] 거절 안내", () => {
  eq(rejectGuideText("abort_trip", "ORDER_STATE", "T-5: timed out, waiting for the arm answer"),
    "팔 답을 기다리는 중입니다. 잠시 뒤 보류로 바뀌면 [접수됨으로 되돌림]으로 처리하세요.");
});
```

`rejectGuideText`가 시험 파일 import에 없으면 더합니다. 거절 안내 표는 `test/reject_guide_cases.json`과 맞춰 보는 시험(`words.test.js` 210행 근처, `tests/service_bridge/unit/test_reject_guide_source.py`)이 있으므로, 새 줄에 맞는 사례를 그 JSON에 더하고 `source`는 `pc/fleet_core/fleet_core/orders/orchestrator.py`로 둡니다(기존 사례 꼴을 따름). 일반 운영 줄의 기대 글은 지금 `ALERT_BODY`가 내는 글입니다. 다르면 지금 글에 맞춥니다(바꾸지 않는 것이 목적).

- [ ] **Step 2: 시험이 실패하는지 봅니다**

Run: `bash pc/service_bridge/service_bridge/web/static/test/run_headless.sh 2>&1 | grep -v "^ok" | tail -4`
Expected: 위 두 시험이 FAIL입니다.

- [ ] **Step 3: 고칩니다**
  - `words.js`: `RL_ALERT_BODY = { ARM_ERROR: …, FILL_FAILED: … }` 상수를 두고 위 글을 그대로 넣습니다. `alertBodyText`에서 `ROBOT_ISOLATED` 갈래 다음, 일반 `ALERT_BODY` 갈래 앞에 출고 팔 · 운반 건 조건을 둡니다. 상수 위 주석에 다음을 적습니다: RL 건 알림만 `arm_ship` + 운반 건을 함께 실음(`orchestrator._stand_outcome`), 일반 운영의 출고 팔 알림(`arm/jobs.py`)에는 운반 건이 없음, "고래밥"은 `stand_kinds` 기본값 `box_blue`의 상품 이름이라 종류를 늘리면 고침.
  - 거절 안내 표에 `{ commands: ["abort_trip"], reason: "ORDER_STATE", match: "timed out, waiting for the arm answer", text: "팔 답을 기다리는 중입니다. 잠시 뒤 보류로 바뀌면 [접수됨으로 되돌림]으로 처리하세요." }`를 비상정지 줄 다음에 더합니다.

- [ ] **Step 4: 시험이 통과하는지 봅니다**

Run: `bash pc/service_bridge/service_bridge/web/static/test/run_headless.sh 2>&1 | grep -v "^ok" | tail -3`
Expected: `실패 0`.

- [ ] **Step 5: 커밋합니다**

```bash
git add pc/service_bridge/service_bridge/web/static/common/words.js pc/service_bridge/service_bridge/web/static/test/words.test.js pc/service_bridge/service_bridge/web/static/test/reject_guide_cases.json
git commit -m "fix(admin): 고래밥 알림이 없는 버튼을 안내하던 글을 고래밥 복구 순서로, 시간 한도 중 강제 종료 거절 안내"
```

---

### Task 3: 관리자 화면 출고 팔 표시를 RL 운영에서 stand_state로 (설계 4-5, G-6)

**Files:**
- Modify: `pc/fleet_manager/fleet_manager/fleet_manager_node.py` (`_arm_rows`, 868 ~ 874행 근처)
- Test: `pc/fleet_manager/test/test_node_stand_lock.py`

**Interfaces:**
- Consumes: `self._stand_arms`(RL 운영에서 stand_state로 락을 보는 팔 집합), `self._stand_state`(`(ArmState, 도착 시각)` 또는 None), `STAND_STALE_S`(1.5).
- Produces: `_arm_rows()`의 각 줄 `(arm, msg, fresh, *arm_task)`. `arm in self._stand_arms`면 `msg`는 `_stand_state`의 값이고, `fresh`는 `at is not None and now - at <= STAND_STALE_S`입니다. 그 밖의 팔은 지금 그대로(`_arm_states`, `comm_timeout_s`)입니다.

- [ ] **Step 1: 실패하는 시험을 씁니다** (기존 `normal` · `rl` 픽스처와 `ShipArm`의 `stand_state` · `stand` 속성 사용)

```python
def _row(fms):
    return next(r for r in fms._arm_rows() if r[0] == ARM)

def test_normal_arm_row_follows_the_arm_state(normal):
    _, msg, fresh, *_ = _row(normal.fms)
    assert fresh and msg.boot_id == "fake1"

def test_rl_arm_row_follows_stand_state(rl):
    rl.stand_state = ArmState.STATE_PICKING
    assert wait_for(lambda: _row(rl.fms)[1].state == ArmState.STATE_PICKING)
    assert _row(rl.fms)[1].boot_id == "stand1" and _row(rl.fms)[2]

def test_rl_arm_row_goes_stale_with_stand_state(rl):
    rl.stand = False
    time.sleep(STAND_STALE_S + 0.3)
    assert time.monotonic() - rl.fms._arm_states[ARM][1] < 0.5   # 가짜 팔 상태는 살아 있음
    assert _row(rl.fms)[2] is False
```

- [ ] **Step 2: 시험이 실패하는지 봅니다**

Run(venv 끈 셸): `tools/ci/run_ros_local.sh fleet_manager`
Expected: `test_rl_arm_row_*` 두 시험이 FAIL입니다(줄이 가짜 팔 값). 다른 시험은 PASS이고, 알려진 기존 실패 `test_mode_wiring.py::test_dispatch_is_closed_until_the_system_mode_comes_and_pode_waits_follow_their_mode`는 예외입니다.

- [ ] **Step 3: 고칩니다.** `_arm_rows`에서 `arm in self._stand_arms`이면 위 Interfaces대로 `_stand_state`를 씁니다. 주석에 "판단(`_fresh_lock_state`)과 표시를 같은 원천으로(G-6, 12-24)"를 적습니다. 관리자 화면 · 브리지 · `adapters`는 바꾸지 않습니다.

- [ ] **Step 4: 시험이 통과하는지 봅니다**

Run(venv 끈 셸): `tools/ci/run_ros_local.sh fleet_manager`
Expected: 새 시험 셋 PASS, 실패는 위 기존 실패 하나뿐입니다. 결과 줄을 PR 본문에 옮깁니다.

- [ ] **Step 5: 커밋합니다**

```bash
git add pc/fleet_manager/fleet_manager/fleet_manager_node.py pc/fleet_manager/test/test_node_stand_lock.py
git commit -m "feat(fleet): RL 운영에서 관리자 화면 출고 팔 줄을 stand_state로 (G-6)"
```

---

### Task 4: 문서: 명세 2.1 정정과 RL 운영 실행 안내 (설계 4-1 ⑤ · 4-3)

**Files:**
- Modify: `docs/설계/인터페이스_명세.md` (2.1 79행 근처, 판 기록 표)
- Modify: `design/CHANGELOG.md`
- Create: `docs/RL_운영_실행_안내.md`
- Modify: `CLAUDE.md`, `AGENTS.md` (안내판 표에 한 줄)

**Interfaces:**
- Consumes: Task 1 · 2의 동작과 화면 글(안내 문서의 "막혔을 때" 절).

- [ ] **Step 1: 명세 2.1을 고칩니다.** 79행의 "쥔 채 멈춤 · 자리 모름 · `ARM_FAULT` … `HELD(ARM_FAULT)`"를 코드(`stand.py` `judge_stand`)에 맞춥니다.
  - 집기 · 세우기 실패(`PICK_FAILED` · `STAND_FAILED`)는 상자 자리가 모름 · 바구니여도 `FILLING_PAUSE(PICK_FAILED)`입니다.
  - 쥔 채 멈춤(`GRIPPER`) · `ARM_FAULT` · 도중 `LOCK_RELEASED`(받침 위가 아님) · `UNKNOWN_TARGET` · 결과 모름 · 시간 한도는 `HELD(ARM_FAULT)`입니다.
  - 판은 올리지 않고 "본문 정정(판 · contract 그대로)"으로 판 기록 표에 한 줄을 적습니다(#109의 v0.28 정정과 같은 꼴). `design/CHANGELOG.md`에도 한 줄 더합니다.

- [ ] **Step 2: `docs/RL_운영_실행_안내.md`를 씁니다.** 절은 설계 4-3 표의 여섯 줄을 따릅니다.
  1. 켜기
  2. 실행 명령: `ros2 launch iponic_bringup pc.launch.py use_fake:=true fake_arms:="… arm_ship" fake_stand_box:=false params_file:=<RL용 설정>`. 관리자 화면까지 보려면 가짜 central · 브리지 대역을 끄고(`fake_central:=false bridge_stub:=false`, 이름은 `bringup/iponic_bringup/launch/pc.launch.py`에서 확인) central · 웹 브리지를 따로 띄우는 구성과 비상정지 입력원을 적습니다(`pc/service_bridge/README.md`). 켜졌는지 확인의 상태는 "담는 중"입니다(RL 건은 `FILLING`부터 보고).
  3. 켜고 끄는 순서 T-1 ~ T-4. RL 설계 4-2에서 옮겨 적습니다(`reports/스프린트_7회차/설계_RL상품_StandBox_적재_2026-12-19.md`).
  4. 켜졌는지 확인
  5. 끄기 · 되돌리기
  6. 막혔을 때

  상품은 "고래밥"으로 씁니다. 끝에 "RL 운영 중 관리자 화면 출고 팔 표시는 세우기 노드 기준"을 적습니다(계획 안의 이름 "Task 3"은 쓰지 않음). 머리에 판 · 날짜를 두고, 끝에 판 기록 표를 둡니다.

- [ ] **Step 3: 안내판에 한 줄 더합니다.** `CLAUDE.md`와 `AGENTS.md`의 표에 `| 고래밥(RL 상품) 운영 켜기 · 끄기 · 막혔을 때 | docs/RL_운영_실행_안내.md |`를 같은 자리에 넣습니다(두 파일을 같은 커밋에서).

- [ ] **Step 4: 커밋 전 검토를 거칩니다.** 명세를 바꿨으므로 decision-scout · spec-reviewer를 돌리고 [위반]을 모두 고친 뒤, 작업 트리에서 `bash .claude/hooks/precommit-review.sh --mark`를 돌립니다. `git add` · `--mark` · `git commit`은 따로 부릅니다.

- [ ] **Step 5: 커밋합니다**

```bash
git add "docs/설계/인터페이스_명세.md" design/CHANGELOG.md docs/RL_운영_실행_안내.md CLAUDE.md AGENTS.md
git commit -m "docs: 명세 2.1 고래밥 실패 대응을 코드에 맞춤(본문 정정), 고래밥 운영 실행 안내"
```

---

### Task 5: 함께 확인: 세우기 노드 + 관제 (설계 4-4, 손 확인)

코드는 바꾸지 않습니다. 채희주 님과 시험용 구성(보완 요청 H-5)이 정해진 뒤에 합니다. 이 계획의 PR은 이 확인을 기다리지 않습니다.

- [ ] **Step 1:** 시험용 설정 · 재생 파일 · Pi(또는 로컬 중계)로 세우기 노드를 띄우고, `docs/RL_운영_실행_안내.md`의 명령으로 관제 · 브리지를 띄웁니다. 도메인은 42 ~ 101 중 하나(6 아님)입니다.
- [ ] **Step 2:** 설계 4-4의 여섯 항목을 차례로 보고, 항목마다 통과 · 실패 · 못 냄을 적습니다. 못 낸 항목은 `test_orders_stand.py`의 해당 시험 이름을 적어 갈음합니다.
- [ ] **Step 3:** 결과를 PR 코멘트(또는 8회차 시험 기록)에 남깁니다.

---

### Task 6: contract 1.12 주석 묶음 (설계 4-6, 8회차 마감 때)

다른 contract 변경이 생기면 그때 함께, 없으면 8회차 마감 때 따로 PR을 엽니다. 칸 · 타입 · 이름은 바꾸지 않습니다.

**Files:**
- Modify: `interfaces/fleet_interfaces/contract.yaml` (`version: "1.12"`, 머리 판 기록 한 줄)
- Modify: `interfaces/fleet_interfaces/action/StandBox.action` (주석 두 곳)
- Modify: `interfaces/fleet_interfaces/msg/SystemMode.msg` (1행 머리 주석)
- Modify: `docs/설계/인터페이스_명세.md` (머리의 기준 버전 줄, 4.6 블록 주석, 판 기록)
- Modify: `design/CHANGELOG.md`
- Test: `pc/fleet_core/test/test_contract.py` (`test_the_contract_is_version_1_11` → 1_12)

- [ ] **Step 1: 시험을 먼저 바꿉니다.** `test_the_contract_is_version_1_12`로 이름을 바꾸고, `== "1.12"`를 기대하게 합니다.
- [ ] **Step 2:** `PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test/test_contract.py -q`가 FAIL인지 봅니다.
- [ ] **Step 3: 주석을 고칩니다.**
  - `StandBox.action` `request_id` 주석: "관제는 `trip_id#boot_id.attempt`(IR-20 예외, 명세 4.6)".
  - `REASON_NOT_READY` 주석: "시작하지 않음. 팔은 움직이지 않음. 관제는 상자가 받침 위이고 `home_pending`이 거짓일 때만 다시 보내기 한도 안에서 같은 건을 다시 보냄(그 밖은 `HELD(ARM_FAULT)`)". 옛 "관제가 다시 보내는 사유는 이것뿐"은 다시 보내기 사유(`LOCK_RELEASED` · `MODE_MISMATCH` + 받침 위)와 맞지 않으므로 이 문장으로 바꿉니다.
  - `SystemMode.msg` 1행: "운영 모드 (/system/mode). 브리지가 켤 때 정하고, 웹 전환 때 다시 냄(재시작 없음)". 명세 309행과 같습니다.
  - `contract.yaml` 머리: `# 1.12 (날짜): 주석만 — StandBox request_id · NOT_READY, SystemMode 머리 주석. 칸 · 타입 변경 없음.`
  - 명세: 머리의 기준 버전을 1.12로, 310행의 "다음 contract 판에서 고침" 문구를 지우고, 판 기록에 한 줄. `design/CHANGELOG.md`에 한 줄.
- [ ] **Step 4:** `colcon build --packages-select fleet_interfaces`(`--symlink-install` 없이, `~/iponic_ws`에서)와 위 pytest를 돌립니다. Expected: 빌드 성공, PASS.
- [ ] **Step 5:** 커밋 전 검토(decision-scout · spec-reviewer) → `--mark` → 커밋합니다.

```bash
git commit -m "chore(contract): 1.12 주석만 — StandBox request_id · NOT_READY, SystemMode 머리 주석"
```

---

## 마무리 (Task 1 ~ 4 뒤)

- PR 하나로 올립니다(base `dev`). 제목: `feat(RL): 고래밥 주문 남은 일 — 막힘 알림 · 시간 한도 중 강제 종료 · 화면 글 · 출고 팔 표시(G-6) · 실행 안내`.
- 리뷰어는 박정욱 님(PJW-1)입니다. Task 3이 주행 관제 파일이라 그 범위를 본문에 밝힙니다.
- 본문에 #106 "남은 일"의 처리를 적습니다: ①②는 Task 1, ③은 Task 1, ④는 대원칙으로 하지 않음, ⑤는 Task 4(주석은 Task 6).
- 본문에 시험 결과를 적습니다: fleet_core 전체, 화면 시험, 로컬 ROS(`fleet_manager`, 기존 실패 하나 명시).
- `ci-ros` 라벨은 붙이지 않습니다.

## 판 기록

| 날짜 | 판 | 내용 |
|---|---|---|
| 2026-12-24 | v0.1 | 처음 씀. 설계 v0.3 기준, Task 1 ~ 4는 한 PR, Task 5는 손 확인, Task 6은 8회차 마감 때 |
| 2026-12-24 | v0.2 | Codex 검토 반영: Task 1 `arm_error` 식을 "HELD(ARM_FAULT) 아닌 모든 `home_pending` 결과"로(비상정지 보류 · PAUSE 시험 더함), NOT_STARTED 시험에 대기 뒤 확인, Task 2 `reject_guide_cases.json` 사례, Task 4 관리자 화면 구성 · "담는 중". Task 6 `NOT_READY` 주석에 "다시 보내기 한도 안에서"를 더할 것 |
