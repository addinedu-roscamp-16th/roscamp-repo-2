# PR #97 수정: 주행 관제에서 RL 운반 건 배차 막기 (K-2) 구현 계획

> **기록(2026-12-25 덧붙임):** 이 계획(주행 관제 RL 운반 건 배차 막음, K-2)은 PR #97에 함께 넣어 `dev`에 병합했습니다. 본문은 그때 내용 그대로 보관합니다.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `feat/rl-order-flow`(PR #97)에 주행 관제 최소 수정(K-2)을 더합니다. 브리지가 넘긴 RL 운반 건(`box_blue`)을 주행 관제가 Pode에 배차하지 않게 해서, PR #97을 계획 2보다 먼저 병합해도 일반 흐름이 막히지 않게 합니다.

**Architecture:** 주행 관제 설정에 `stand_kinds`(기본 `["box_blue"]`)를 더합니다. `OrderOrchestrator._waiting_orders`는 품목에 이 상품이 하나라도 있는 주문을 대기 주문에서 뺍니다. 용량 초과 주문을 빼는 방식과 같습니다. WORK 호출과 묶기는 모두 `_waiting_orders`를 거치므로(dev `orchestrator.py` 346 · 1555행), 대기 주문에서 빠진 운반 건에는 배차 호출(`DispatchCmd WORK`)과 묶기가 일어나지 않고 DB에는 `RECEIVED`로 남습니다. 브리지 · 주문 DB · contract는 바꾸지 않습니다.

**Tech Stack:** Python 3.12, pytest(`fleet_core`는 ROS 없이 돎), ruff 0.17.6

**Spec:**
- 설계 6판 8-3 K-2: `origin/docs/rl-standbox-design`의 `reports/스프린트_7회차/설계_RL상품_StandBox_적재_2026-12-19.md`
- 결정 기록: PR #97 코멘트(heejuchae 12-22)와 답변 https://github.com/addinedu-roscamp-16th/roscamp-repo-2/pull/97#issuecomment-7948859019

## Global Constraints

- 막는 곳은 주행 관제 한 곳뿐입니다. 브리지 `head_item` · `list_board_trips` · `list_open_trips`와 주문 DB는 바꾸지 않습니다. 브리지 설정 키(`rl_handoff_enabled` 등)도 두지 않습니다.
- 설정 이름은 `stand_kinds`입니다(설계 K-2). 기본값은 `["box_blue"]`입니다. 기본 · 실물 yaml에 같은 값으로 적고, 키가 없는 옛 파일도 읽히게 `OPTIONAL`에 넣습니다. 빈 목록이면 거르지 않습니다.
- 판정은 "주문 품목(`OrderRecord.items`의 키) 중 하나라도 `stand_kinds`에 있음"입니다. 접수가 `box_blue`를 따로 나누므로 실제로는 품목 전부와 같습니다. 섞여 와도 Pode는 `box_blue`를 담지 못하므로 빼는 쪽이 안전합니다(계획 작성자 판단).
- K-3 이후는 넣지 않습니다: StandBox 클라이언트, `stand_enabled`, [RL 바구니 준비], 경고 이벤트.
- **보장 범위:** 주문판의 RL 운반 건에 대한 **자동 배차 · 묶기**만 막습니다. 운영자 관리 명령은 RL 운반 건에도 지금처럼 동작하고, 그 결과로 상태 보고가 나갑니다.
  - 대상: 로봇에서 떨어진 보류(`_detached`)와 로봇 없는 담기 멈춤(`_parked`)에 대한 `requeue_trip` · `resume_fill` · `force_partial` · `abort_trip`(dev `recovery.py` 82 · 207 · 249행, `orchestrator.py` 977 · 1031행)
  - `requeue_trip`으로 `RECEIVED`가 된 RL 운반 건은 다시 배차되지 않습니다. Task 2에서 시험합니다.
- **기존 진행 RL 운반 건 정책:** `box_blue`는 마이그레이션 · 시드에서 재고 0이므로, 이 수정 전에 Pode에 묶인 RL 운반 건은 없어야 합니다. 배포 전 Task 3 Step 3의 조회로 확인합니다. 만약 있으면 운영자가 기존 관리 명령(`abort_trip` 등)으로 정리합니다. 배차 · 처리는 계획 2부터입니다.
- **바꾸지 않는 동작(PR 본문에 적음):**
  - 청소 로봇의 `clean_wait_first_order`(기본 끔)는 원본 주문판을 봅니다. 켜져 있으면 RL 운반 건 하나만 있어도 청소가 시작됩니다(dev `manager.py` 162행, `traffic/zone/cleaning.py` 435행).
  - 용량 초과 경고 `ORDER_OVER_CAPACITY`는 RL 운반 건에도 그대로 납니다(dev `orchestrator.py` 275행). 접수가 1개씩 나누므로 실제로는 나지 않습니다.
  - fake central(`fake_central_node.py` 198행)과 `fleet_manager` 어댑터(`adapters.py` 287행)는 품목 이름을 그대로 넘기므로 고치지 않습니다.
  - 월드 시뮬레이터 완료 판정(`world/stations.py` 109행)은 남은 RL 운반 건을 기다립니다. 이 계획은 RL 시나리오를 더하지 않습니다(계획 2 몫).
- contract · 인터페이스 명세는 바꾸지 않습니다.
- `ci-ros` 라벨은 붙이지 않습니다. `fleet_core` 시험은 ROS 없이 돌므로 PR 전에 로컬에서 ROS 없는 셸로 돌립니다.
- 문서 · 커밋 메시지 · 시험 이름 설명은 한국어로 씁니다. 기존 시험 이름 규칙(영어 문장형 `test_...`)은 따릅니다.
- push · PR 본문 수정은 사용자가 요청할 때 합니다.

## Review Focus

1. **RL 운반 건이 맨 앞이고 일반 운반 건이 뒤에 있는 주문판:** 일반 운반 건이 첫 호출에 묶여야 합니다. RL 건이 줄 앞을 막으면 안 됩니다. → Task 2의 `test_a_stand_order_ahead_does_not_block_the_next_order`
2. **Pode가 남아 있어도** RL 운반 건 하나만 있는 주문판에는 호출이 하나도 나가지 않아야 합니다. `NO_ROBOT` 피드백 경고에도 RL 운반 건 id가 들어가지 않아야 합니다. → Task 2의 처음 두 시험
3. **yaml에 문자열 하나로 잘못 적음**(`stand_kinds: box_blue`): 문자열은 글자 단위로 `in` 검사되므로 조용히 틀립니다. 읽을 때 거절해야 합니다. → Task 1의 `test_stand_kinds_must_be_a_list_of_names`
4. **주행 관제 재시작 · 운영자 되돌림:** 재시작 뒤 처음 받은 주문판에 RL 운반 건이 있어도 같은 길(`on_order_board` → `_waiting_orders`)이라 배차되지 않아야 합니다. 시험 1이 이 경우를 덮습니다. 복구가 되살린 RL 보류를 운영자가 [접수됨으로 되돌림]해 `RECEIVED`가 된 뒤에도 배차가 0건이어야 합니다. → Task 2의 `test_requeue_of_a_stand_order_reports_received_and_dispatches_nothing`
6. **기록 재생:** `tools/replay.py`는 기록의 params를 `FleetParams(**...)`로 바로 만듭니다(dev 99행). 그래서 yaml 검사를 거치지 않습니다. 새 기록의 JSON 목록도 tuple이 되어야 하고, 키가 없는 옛 기록은 기본값이어야 합니다. → Task 1의 `test_direct_construction_turns_stand_kinds_into_a_tuple`
5. **RL 운반 건이 주문판에서 빠질 때**(취소 등): 열린 호출이 없었으므로 취소 명령(`CancelDispatchCmd`)도 나가지 않아야 합니다. → Task 2의 `test_a_stand_order_leaving_the_board_cancels_nothing`

---

## 준비 (작업 공간)

- [ ] worktree를 만듭니다. `feat/rl-order-flow`는 지금 어느 worktree에도 없습니다.

```bash
cd /home/ane/dev_ws/roscamp-repo-2
git worktree add /home/ane/dev_ws/roscamp-rl-order-flow feat/rl-order-flow
cd /home/ane/dev_ws/roscamp-rl-order-flow && git log --oneline -1   # c20190e
```

- dev를 병합하지 않습니다. 브랜치가 dev보다 2커밋 뒤지만 둘 다 문서 커밋(#98 · #99)이고 이 수정과 겹치지 않습니다.
- 수정 전 기준 시험: `PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test -q`를 돌려 통과 수를 적어 둡니다(2분 남짓).

### Task 1: 설정 `stand_kinds`

**Files:**
- Modify: `pc/fleet_core/fleet_core/data/fleet_params.yaml`, `pc/fleet_core/fleet_core/data/fleet_params_real.yaml` (같은 한 줄)
- Modify: `pc/fleet_core/fleet_core/common/params.py`
  - `OPTIONAL`
  - `FleetParams` 필드(`swap_timeout_by_arm` 근처)
  - `check_types`의 `swap_timeout_by_arm` 분기 옆
  - `__post_init__`(dev 225행)
- Test: `pc/fleet_core/test/test_params_validate.py`, `pc/fleet_core/test/test_record_head.py`

**Interfaces:**
- Produces: `FleetParams.stand_kinds: tuple`, 기본 `("box_blue",)`. 만드는 길(yaml 읽기, `FleetParams(**...)` 직접 생성, `dataclasses.replace`)과 상관없이 늘 `tuple[str, ...]`입니다. Task 2가 `self.params.stand_kinds`로 씁니다.

- [ ] **Step 1: 실패하는 시험 쓰기**

이 파일의 기존 시험들이 임시 yaml을 쓰는 방식(기본 파일을 읽어 키를 바꿔 쓰는 도우미)을 그대로 따릅니다.

```python
def test_the_shipped_file_holds_back_box_blue():
    assert load_params().stand_kinds == ("box_blue",)

def test_an_old_file_without_stand_kinds_reads_as_box_blue(tmp_path):
    assert load_params(write(tmp_path, without("stand_kinds"))).stand_kinds == ("box_blue",)

def test_stand_kinds_reads_a_list_as_a_tuple(tmp_path):
    # yaml에 stand_kinds: [box_blue, box_red]
    assert params.stand_kinds == ("box_blue", "box_red")

def test_an_empty_stand_kinds_is_allowed(tmp_path):
    # stand_kinds: [] → ()
    assert params.stand_kinds == ()

def test_stand_kinds_must_be_a_list_of_names(tmp_path):
    # "box_blue"(문자열), [1], [""] 각각
    with pytest.raises(ValueError, match="stand_kinds must be a list of product kinds"):
        load_params(path)

def test_direct_construction_turns_stand_kinds_into_a_tuple():
    # tools/replay.py처럼 yaml을 거치지 않는 길
    params = dataclasses.replace(load_params(), stand_kinds=["box_blue"])
    assert params.stand_kinds == ("box_blue",)
    with pytest.raises(ValueError, match="stand_kinds must be a list of product kinds"):
        dataclasses.replace(load_params(), stand_kinds="box_blue")
```

- 거절 시험은 `unknown keys` 오류에도 `stand_kinds`가 들어가 구현 전에도 통과할 수 있습니다. 그래서 새 검사 문구(`stand_kinds must be a list of product kinds`)로 맞춥니다.
- 키 없는 옛 기록의 재생은 `test_an_old_file_without_stand_kinds_reads_as_box_blue`와 같은 기본값을 따르므로 따로 시험하지 않습니다.

- [ ] **Step 2: 실패 확인**

Run: `PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test/test_params_validate.py -q -k "stand_kinds or box_blue"`
Expected: 새 시험 6개가 모두 FAIL (`AttributeError`, `unknown keys ['stand_kinds']`, 또는 문구 불일치)

- [ ] **Step 3: 구현**

- `FleetParams`에 `stand_kinds: tuple = ("box_blue",)`를 더합니다. 위에 한 줄 주석을 답니다: "RL 상품(출고 팔이 세워 싣는 상품) 종류. 이 상품이 든 운반 건은 Pode에 배차하지 않는다(설계 6판 K-2). 빈 목록이면 거르지 않음".
- `OPTIONAL`에 `"stand_kinds"`를 더합니다.
- 모듈 함수 `_stand_kinds(value) -> tuple`을 둡니다.
  - list 또는 tuple이고 원소가 모두 빈 글자가 아닌 `str`이면 `tuple(value)`를 돌려줍니다.
  - 아니면 `ValueError(f"stand_kinds must be a list of product kinds, got {value!r}")`를 냅니다.
- `__post_init__`에서 `object.__setattr__(self, "stand_kinds", _stand_kinds(self.stand_kinds))`를 합니다. frozen dataclass이므로 이 방법을 씁니다. 그러면 yaml 읽기와 `tools/replay.py`의 직접 생성이 같은 검사 · 변환을 거칩니다.
- `check_types`에 `stand_kinds` 분기를 더해 `_stand_kinds`를 부릅니다. 이 분기가 없으면 마지막 `else`(숫자 검사)에 걸립니다. 오류 문구 앞에 `{source}: `를 붙입니다.
- `fleet_params.yaml` · `fleet_params_real.yaml` 두 파일에 같은 줄 `stand_kinds: [box_blue]  # RL 상품: Pode에 배차하지 않음(K-2)`을 넣습니다.
  - `test_the_only_intended_omission_is_zone_clear_m`가 기본 파일에서 빠진 필드를 `{"zone_clear_m", "swap_timeout_by_arm"}`로 고정하고 있어서입니다.
  - 두 파일에 같은 값으로 넣으므로 `test_params_real`(두 파일 차이 키 고정)은 그대로 통과합니다.
  - `OPTIONAL`에 넣는 것은 키가 없는 옛 파일을 위해서입니다.
- 같은 시험의 `OPTIONAL ==` 기대 목록에 `"stand_kinds"`를 더합니다. 주석은 `# RL 상품 종류(12-22, PR #97 K-2): 없으면 box_blue`입니다.
- 기존 시험 두 개의 기대값을 고칩니다. 고치지 않으면 tuple과 list 차이로 실패합니다(Codex 재현).
  - `test_params_validate.py`의 `test_code_defaults_match_the_shipped_file_except_record_compat_watches`(dev 231행): 비교 전에 yaml 값이 list면 `tuple(...)`로 바꿔 비교합니다. `RECORD_COMPAT`는 그대로입니다.
  - `test_record_head.py`의 `test_the_first_line_holds_the_robots_the_params_and_the_map_text`(dev 35행): 기대값 `"params": asdict(params)`를 `json.loads(json.dumps(asdict(params)))`로 바꿉니다. 기록은 JSON이라 tuple이 목록이 됩니다.

- [ ] **Step 4: 통과 확인**

Run: `PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test/test_params_validate.py pc/fleet_core/test/test_params_real.py pc/fleet_core/test/test_record_head.py -q`
Expected: 모두 PASS. `tools/replay.py` 시험이 있으면(`git grep -l replay pc/fleet_core/test tools`) 함께 돌립니다.

- [ ] **Step 5: 커밋**

```bash
git add pc/fleet_core/fleet_core/common/params.py pc/fleet_core/fleet_core/data/fleet_params.yaml pc/fleet_core/fleet_core/data/fleet_params_real.yaml pc/fleet_core/test/test_params_validate.py pc/fleet_core/test/test_record_head.py
git commit -m "feat(fleet): 설정 stand_kinds(RL 상품 종류, 기본 box_blue)"
```

### Task 2: 대기 주문에서 RL 운반 건 빼기

**Files:**
- Modify: `pc/fleet_core/fleet_core/orders/orchestrator.py`
  - `_waiting_orders`(dev 1533행 근처)와 그 docstring
  - `__init__` docstring의 params 설명(165행 근처)
- Modify: `pc/fleet_core/fleet_core/orders/pseudocode.md` 2단계 "대기 주문 =" 줄
- Test: `pc/fleet_core/test/test_orders_dispatch.py`, `pc/fleet_core/test/test_orders_detached.py`

**Interfaces:**
- Consumes: `FleetParams.stand_kinds` (Task 1)
- Produces: 없음(내부 동작만 바뀜)

- [ ] **Step 1: 실패하는 시험 쓰기** (`test_orders_dispatch.py` 끝, 기존 `make()` · `T1` · `T2` 사용)

```python
RL = OrderRecord("T-5", {"box_blue": 1})

def test_a_stand_order_opens_no_work_call():
    o = make()
    o.on_order_board("RUN", [RL])
    assert o.take_output() == []

def test_a_stand_order_ahead_does_not_block_the_next_order():
    o = make()
    o.on_order_board("RUN", [RL, T1])
    assert o.take_output() == [DispatchCmd(1, "WORK")]
    o.on_dispatch_result(1, True, "r1")
    assert o.order_of("r1") == "T-1"

def test_no_robot_feedback_leaves_out_stand_orders():
    o = make()
    o.on_order_board("RUN", [RL, T1])
    o.take_output()
    o.on_dispatch_feedback(1, "", NO_ROBOT)
    assert o.take_output() == [EventOut("WARN", "NO_ROBOT_AVAILABLE",
                                        "['T-1'] wait and no robot can take them")]

def test_a_stand_order_leaving_the_board_cancels_nothing():
    o = make()
    o.on_order_board("RUN", [RL, T1])
    o.take_output()
    o.on_order_board("RUN", [T1])
    assert o.take_output() == []
```

NO_ROBOT 경고 문구는 기존 `test_no_robot_feedback_names_the_waiting_orders`의 기대값 형식을 확인해 맞춥니다.

`test_orders_detached.py` 끝에는 되돌림 시험을 더합니다. 기존 `test_requeue_trip_with_nothing_placed_reports_received_then_binds_again`(dev 162행)과 같은 틀입니다.

```python
def test_requeue_of_a_stand_order_reports_received_and_dispatches_nothing():
    rl = OrderRecord("T-5", {"box_blue": 1})
    o = make()
    o._detached["T-5"] = _DetachedHold("", "FLEET_RESTART", {"box_blue": 1}, {}, {})
    o.on_order_board("RUN", [rl])
    assert not dispatches(o.take_output())
    assert o.on_trip_command("requeue_trip", "T-5", {}) == (True, "", "")
    assert o.take_output() == [ReportTripCmd("T-5", "", TRIP_RECEIVED, {}, {})]
    o.on_report_applied("T-5", "APPLIED")
    assert not dispatches(o.take_output())
```

`ReportTripCmd`의 마지막 칸(missing)은 기존 시험처럼 `_DetachedHold`의 missing 값을 그대로 따릅니다. 빈 dict가 다른 모양으로 나오면 기존 시험의 결과 모양에 맞춥니다.

빈 `stand_kinds`는 Task 1에서 읽기를 시험하므로, 여기서는 "빈 설정이면 RL도 배차됨" 시험 하나만 더합니다. `dataclasses.replace(load_params(), stand_kinds=())`로 만든 params를 `OrderOrchestrator`에 직접 넘기고, `[RL]` 주문판에 `DispatchCmd(1, "WORK")`가 나오는지 봅니다.

- [ ] **Step 2: 실패 확인**

Run: `PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test/test_orders_dispatch.py pc/fleet_core/test/test_orders_detached.py -q -k stand`
Expected: 빈 설정 시험만 PASS, 나머지 5개 FAIL(RL에 `DispatchCmd`가 나감)

- [ ] **Step 3: 구현**

`_waiting_orders`의 걸러내기 조건에 "`o.items`의 키 중 `self.params.stand_kinds`에 든 것이 없음"을 더합니다. docstring에 한 줄을 더합니다: "RL 상품(`stand_kinds`)이 든 주문은 Pode가 담을 수 없어 빼고 `RECEIVED`로 둔다(설계 6판 K-2, 처리는 계획 2 K-3)". `pseudocode.md`의 "대기 주문 =" 줄에도 같은 조건을 더합니다.

- [ ] **Step 4: 통과 확인 (fleet_core 전체)**

Run: `PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test -q`
Expected: 준비 단계의 기준 통과 수 + 새 시험 수, 실패 0

- [ ] **Step 5: 커밋**

```bash
git add pc/fleet_core/fleet_core/orders/orchestrator.py pc/fleet_core/fleet_core/orders/pseudocode.md pc/fleet_core/test/test_orders_dispatch.py pc/fleet_core/test/test_orders_detached.py
git commit -m "fix(fleet): RL 운반 건(stand_kinds)은 대기 주문에서 빼 Pode에 배차하지 않음 (K-2)"
```

### Task 3: 검사와 PR 본문 초안

**Files:**
- Create: PR 본문 초안 `/tmp/claude-1000/s/631457453149/scratchpad/pr97-body.md` (저장소에 넣지 않음)

- [ ] **Step 1: ROS 없는 수집 검사.** ROS를 source하지 않은 새 셸(`env -i HOME=$HOME PATH=/usr/bin:/bin bash -c '...'`)에서 돌립니다.

```bash
PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test --collect-only -q | tail -3
```

Expected: 수집 오류 0

- [ ] **Step 2: ruff**

Run: `ruff check pc/fleet_core`
Expected: 이 브랜치가 더한 줄에 새 경고 없음(기존 경고 수는 dev와 같음)

- [ ] **Step 3: 기존 진행 RL 운반 건 확인 (배포 전)**

PR #97 마이그레이션을 적용한 정상 DB와 시험 모드 DB에서 각각 돌립니다. 접속 방법은 `design/db/DB_접속_안내.md`를 따릅니다.

```sql
SELECT t.trip_id, t.status, t.robot_id
FROM trip t JOIN v_rl_trip USING (trip_id)
WHERE t.status NOT IN ('RECEIVED', 'SHIPPED', 'PARTIAL', 'CANCELLED');
```

Expected: 0행. 행이 있으면 PR 본문에 적고, 정리할지는 사용자에게 묻습니다(Global Constraints의 기존 진행 RL 운반 건 정책).

- [ ] **Step 4: PR 본문 초안**

- 맨 위 "계획 2와 함께 병합 — 이 PR만 병합하지 않음"과 그 까닭을 지웁니다.
- 대신 "주행 관제가 RL 운반 건을 배차하지 않으므로(K-2) 먼저 병합해도 됨"을 씁니다.
- 커밋 목록에 Task 1 · 2 커밋을 더합니다.
- "`box_blue` 재고 0, 입고 금지" 절을 고칩니다. 입고해도 Pode에 배차되지 않고, RL 운반 건이 `RECEIVED`로 남아 고객 화면에 "RL 상품 준비 중"이 뜹니다. 실제 처리는 계획 2 뒤입니다. 그래서 계획 2 전에는 입고하지 않기를 권합니다.
- 시험 절에 fleet_core 결과를 더하고, "ROS 코드는 바꾸지 않았으므로" 문장을 고칩니다. `fleet_core`는 ROS 없이 도는 시험이고, `ci-ros` 라벨은 붙이지 않습니다.
- "주행 관제가 바꾸지 않는 동작" 절을 둡니다. Global Constraints의 네 줄을 옮깁니다(운영자 관리 명령, 청소 `clean_wait_first_order`, 용량 초과 경고, 시뮬레이터 완료 판정).
- 리뷰 요청 대상에 주행 관제 담당을 적습니다.

- [ ] **Step 5: 사용자 확인**

사용자에게 초안과 시험 결과를 보이고 push · PR 본문 수정 · 리뷰 요청 여부를 묻습니다. 요청이 있을 때만 `git push`와 `gh pr edit 97 --body-file ...`을 합니다.
