# FillBasket feedback 종류별 담은 수 (contract 1.5) 관제 쪽 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** fleet이 담기 진행 · 팔 재시작 · 결과 없는 보류에서 담은 수를 "목표 앞 종류부터 채운 합계"가 아니라 Phody가 보낸 종류별 값으로 쓴다.

**Architecture:** `FillBasket` feedback에 `OrderItem[] placed`(종류별 누적)를 더한다(contract 1.5). fleet 노드가 이를 dict로 바꿔 `manager.on_fill_feedback`에 새 인자(기본값 `None`)로 넘기고, `ArmJobs`가 그 dict를 그대로(목표 범위로 잘라) `ArmFillProgress` · `ArmFillPlaced`에 싣는다. 종류별 값이 비어 오면 지금처럼 `first_items`로 채우고 WARN을 낸다. 주문 코어(`orchestrator.py`)는 지금처럼 dict를 받으므로 바꾸지 않는다.

**Tech Stack:** ROS 2 Jazzy, Python 3, pytest, colcon

**Spec:** `reports/스프린트_5회차/개발안내_Phody_종류별_담은수_2026-12-04_AI용.md` (K-I1 ~ K-I6, K-F1 ~ K-F4, K-V). 결정 계기: 같은 폴더의 사람용과 이 대화의 1안 결정(2026-12-04)

## Global Constraints

- 기준: `dev` `59e063b`(contract 1.4). 작업 브랜치 `feat/sprint5-fill-placed-kinds`를 고정 저장소 `/home/ane/dev_ws/roscamp-repo-2`에서 `dev`로부터 만든다(worktree를 만들지 않음).
- 작업 폴더에 남의 변경이 있다: `.gitignore`(수정), `reports/로그_수집_서버/`(추적 안 됨). 손대지 않고 커밋에 넣지 않는다. `git stash`를 쓰지 않는다.
- IR-90: `FillBasket.action` · `contract.yaml` · 인터페이스 명세를 **같은 커밋**에서 고친다. 커밋 메시지에 바꾼 인터페이스 이름(`FillBasket` feedback `placed`)을 적는다. 통신 규칙에는 `FillBasket` feedback을 다루는 IR이 없어 바꾸지 않는다.
- IR-02: contract 변경 이력에 구역과 다시 빌드할 쪽을 적는다. 이력 줄: `# 1.5 (2026-12-04): 로봇 ↔ fleet(E) — FillBasket feedback에 placed(OrderItem[], 종류별 담은 수 누적). result 칸 · 사유는 그대로 — fleet · 가짜 작업대 · Phody 다시 빌드`
- feedback 칸 정의(바꾸지 말고 그대로): `OrderItem[] placed           # 이 목표에서 두 팔이 담은 종류별 수(누적, 1.5). 관제는 마지막 값을 쓰고, 재시작 뒤 [복구]는 goal items에서 이것을 뺀 나머지로 새 목표` — `int32 placed_total` 바로 뒤, `placed_total` 주석은 `# 이 목표에서 두 팔이 담은 합(누적). placed의 count 합과 같다`.
- 새 사건 코드 둘(WARN, 팔 이름을 robot 칸에): `FILL_PLACED_KINDS_MISSING`(종류별 값이 비어 합계로 채움, 목표마다 한 번), `FILL_PLACED_ADJUSTED`(목표에 없는 종류 · 요청 수 초과를 잘랐거나 합이 `placed_total`과 다름, 목표마다 한 번).
- 문서 · 커밋 메시지는 한국어. 커밋 끝에 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. 커밋 · 푸시는 사용자가 실행을 허락한 뒤에만.
- 시험 명령(관제 PC): `source /opt/ros/jazzy/setup.bash && source install/setup.bash` 뒤 각 패키지 폴더에서 `python3 -m pytest -q -p no:cacheprovider test`.

## Review Focus

1. **종류별 값이 비어 오는 Phody(1.5로 빌드했지만 K-S3 전):** 지금과 똑같이 앞 종류부터 채우고 WARN 한 번. 담기는 멈추지 않는다 → Task 2 `test_kinds_missing_falls_back_to_goal_order_once`.
2. **목표에 없는 종류나 요청보다 많은 값:** 목표 값으로 잘라 쓰고 WARN. 재고를 실제보다 적게 뺄 수 있다(사용자 결정 대기, 아래 "열린 결정") → Task 2 `test_kinds_outside_the_goal_are_clipped_with_a_warning`.
3. **phase만 바뀐 feedback:** 종류별 값이 같으면 진행 보고를 다시 내지 않는다 → Task 2 `test_same_kinds_with_a_new_phase_report_nothing`.
4. **옛 입력 기록 다시 돌리기(인자 4개):** `manager.on_fill_feedback`이 `placed` 없이 불려도 지금처럼 동작 → Task 2 기존 시험이 그대로 통과(4인자 호출을 바꾸지 않음).
5. **두 팔 feedback이 섞여 옴:** 마지막 값이 이긴다(지금과 같음) → Task 2 `test_feedback_with_kinds_reports_them_as_is` 둘째 호출.

## 열린 결정 (실행 전 사용자 확인)

- **D1 범위를 벗어난 값 (확정 2026-12-04, 사용자: 잘라 쓰고 WARN):** 이 계획은 "자르고 WARN"으로 둔다. 검수 의견(관제 관점 7번)은 ERROR + 보류(HELD)가 더 안전할 수 있다고 했다. 사용자가 보류를 고르면 Task 2의 해당 시험 · 구현만 바뀐다. Phody 안내에는 K-T4로 "팀 쪽에서 정하는 중"이라고 적어 두었다.
- **D2 합계로 채우는 대체 처리를 지우는 때:** Phody가 K-S3를 넣고 함께 시험한 뒤(6회차) 별도 커밋으로 지운다. 이 계획에서는 지우지 않는다.

---

### Task 1: contract 1.5 — `FillBasket` feedback `placed`, 명세

**Files:**
- Modify: `interfaces/fleet_interfaces/action/FillBasket.action` (feedback 칸, 33~35행 부근)
- Modify: `interfaces/fleet_interfaces/contract.yaml:7` (`version: 1.5`)와 9행 아래 변경 이력 첫 줄
- Modify: `docs/설계/인터페이스_명세.md` — 머리 판(1행 v0.8 → v0.9) · 수정일, 6행 기준 버전(1.5를 앞에, 1.4를 "직전 기준"으로), 212행 `/workcell/fill_basket` 줄의 "0.6 대비"에 `feedback placed(1.5)` 덧붙임, 4.6 블록 531행 `int32 placed_total` 뒤에 위 칸 정의, 571행 feedback 주석에 `placed` 뜻(K-I5 1 ~ 6을 한 줄로), 573행 "goal items 순서대로 placed_total만큼 뺀 나머지" → "goal items에서 마지막 feedback placed를 뺀 나머지(1.5. placed가 비면 옛 방식)", 8장 이력 맨 위에 v0.9 줄
- Test: `pc/fleet_core/test/test_contract.py:114-116`

**Interfaces:**
- Produces: `FillBasket.Feedback.placed: list[OrderItem]` (생성자 키워드 `placed=`)

- [ ] **Step 1: 버전 시험을 1.5로 바꾼다** — 함수 이름 `test_the_contract_is_version_1_5`, 단언 `== 1.5`.
- [ ] **Step 2: 실패 확인** — `cd pc/fleet_core && python3 -m pytest -q -p no:cacheprovider test/test_contract.py` → `test_the_contract_is_version_1_5` FAIL(1.4).
- [ ] **Step 3: 액션 · contract · 명세 고치기** — 위 Files 그대로. 명세 8장 이력 문구: `| 2026-12-04 | v0.9 | contract 1.5 반영: FillBasket feedback에 placed(종류별 담은 수 누적) 추가, 재시작 뒤 [복구]의 남은 목표 계산을 종류별로(Phody 검토 의견, 1안). result 칸은 그대로이고 종류별 실제 값을 채움. fleet · 가짜 작업대 · Phody 다시 빌드 |`
- [ ] **Step 4: 빌드와 확인** — 저장소 루트에서 `colcon build --symlink-install --packages-select fleet_interfaces && source install/setup.bash && python3 -c "from fleet_interfaces.action import FillBasket; print(FillBasket.Feedback().placed)"` → `[]`. 이어 Step 2 명령 → PASS.
- [ ] **Step 5: 커밋** — `git add` 세 파일 + 시험 파일만. 메시지 `feat(interfaces): contract 1.5 — FillBasket feedback placed(종류별 담은 수)`.

### Task 2: fleet 코어가 종류별 값을 씀

**Files:**
- Modify: `pc/fleet_core/fleet_core/arm/jobs.py` — `_Job`(44~57행)에 `placed: dict[str, int]`(기본 빈 dict)와 `warned: set[str]`(이 목표에서 낸 경고 코드), `on_fill_feedback`(180행), `_on_arm_restart`(317행)
- Modify: `pc/fleet_core/fleet_core/manager.py:210-213`
- Modify: `pc/fleet_core/test/orders_and_arm.py:52-53` (인자를 그대로 넘기므로 키워드도 넘기게 `*args, **kwargs`)
- Test: `pc/fleet_core/test/test_arm_rules.py`(⑪ · ⑫ 절), `pc/fleet_core/test/test_orders_fill_ship.py`

**Interfaces:**
- Consumes: 없음(코어는 ROS 타입을 모름)
- Produces:
  - `ArmJobs.on_fill_feedback(goal_id: int, arm: str, phase: str, placed_total: int, placed: dict[str, int] | None = None) -> None`
  - `Manager.on_fill_feedback(goal_id, arm, phase, placed_total, placed=None) -> None` — `_input("on_fill_feedback", goal_id, arm, phase, placed_total, placed)`로 기록하고, `placed`는 `{text(k): int(v)}`로 바꿔 넘긴다(`None`은 `None` 그대로).

- [ ] **Step 1: 실패하는 시험 쓰기** (`test_arm_rules.py`, `ASK` = `{"A": 2, "B": 2}`)

```python
def test_feedback_with_kinds_reports_them_as_is():
    jobs, _, goal = filling()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 1, {"B": 1})
    assert jobs.take_output() == [ArmFillProgress("r1", {"B": 1})]
    jobs.on_fill_feedback(goal.goal_id, "arm_right", "PLACING", 2, {"A": 1, "B": 1})
    assert jobs.take_output() == [ArmFillProgress("r1", {"A": 1, "B": 1})]

def test_same_kinds_with_a_new_phase_report_nothing():
    jobs, _, goal = filling()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 1, {"B": 1})
    jobs.take_output()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "RETURNING", 1, {"B": 1})
    assert jobs.take_output() == []

def test_a_restart_counts_the_last_kinds():
    jobs, _, goal = filling()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 1, {"B": 1})
    jobs.take_output()
    jobs.on_arm_state("arm_left", "IDLE", "", False, "b2", True)
    assert ArmFillPlaced("r1", {"B": 1}) in jobs.take_output()

def test_kinds_missing_falls_back_to_goal_order_once():
    jobs, _, goal = filling()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 3, {})
    out = jobs.take_output()
    assert ArmFillProgress("r1", {"A": 2, "B": 1}) in out
    assert codes(out).count("FILL_PLACED_KINDS_MISSING") == 1
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 4, {})
    assert "FILL_PLACED_KINDS_MISSING" not in codes(jobs.take_output())

def test_kinds_outside_the_goal_are_clipped_with_a_warning():
    jobs, _, goal = filling()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 4, {"A": 3, "Z": 1})
    out = jobs.take_output()
    assert ArmFillProgress("r1", {"A": 2}) in out
    assert "FILL_PLACED_ADJUSTED" in codes(out)
```

`test_orders_fill_ship.py`에 V2(재시작 → [복구] → 남은 목표)를 코어 전체로:

```python
def test_a_restart_after_kind_feedback_asks_for_the_right_rest():
    # test_one_resume_after_an_arm_restarts_paused_lifts_the_pause_and_asks_the_rest와 같은 준비,
    # 주문만 OrderRecord("T-3", {"A": 1, "B": 1})
    ...
    core.on_fill_feedback(fill.goal_id, "arm_left", "PLACING", 1, {"B": 1})
    core.on_arm_state("arm_left", "IDLE", "", False, "b2", True)   # 재시작(boot_id b1 → b2)
    core.take_output()
    assert core.on_resume_arm("arm_left") == (RESUME_REFILL, "")
    core.step("r1")
    [again] = [c for c in core.take_output() if type(c).__name__ == "FillCmd"]
    assert again.items == {"A": 1}
```

- [ ] **Step 2: 실패 확인** — `cd pc/fleet_core && python3 -m pytest -q -p no:cacheprovider test/test_arm_rules.py test/test_orders_fill_ship.py` → 새 시험 6개 FAIL(`TypeError: ... 5 positional arguments` 또는 단언 실패). 기존 시험은 PASS.
- [ ] **Step 3: `ArmJobs.on_fill_feedback` 구현** — 담은 값 정하기:
  - `placed`가 비어 있지 않으면 목표 `job.items`로 자른다(목표에 없는 종류는 빼고, 종류마다 `min(요청, 값)`, 0 이하는 뺌). 자른 것이 있거나 자른 값의 합 ≠ `placed_total`이면 `FILL_PLACED_ADJUSTED`(목표마다 한 번, `job.warned`로 막음).
  - `placed`가 `None`이거나 비어 있으면 `first_items(job.items, placed_total)`. `placed_total > 0`이고 `placed`가 빈 dict(`None` 아님)면 `FILL_PLACED_KINDS_MISSING`(목표마다 한 번). `None`(옛 기록 · 옛 호출)이면 경고하지 않는다.
  - 정한 값이 `job.placed`와 다를 때만 `job.placed`를 바꾸고 `ArmFillProgress(r.name, dict(job.placed))`를 낸다. `job.placed_total`은 계속 마지막 값을 둔다.
  - `_on_arm_restart`는 `first_items(...)` 대신 `dict(job.placed)`를 쓴다.
- [ ] **Step 4: `Manager.on_fill_feedback`과 `orders_and_arm.py` 고치기** — Interfaces 그대로.
- [ ] **Step 5: 통과 확인** — `cd pc/fleet_core && python3 -m pytest -q -p no:cacheprovider test` → 전부 PASS(기준 1910 passed, 7 xfailed + 새 6개).
- [ ] **Step 6: 커밋** — `feat(fleet_core): 담기 feedback 종류별 담은 수를 진행 · 재시작에 그대로 씀 (contract 1.5)`.

### Task 3: fleet 노드가 feedback `placed`를 넘김

**Files:**
- Modify: `pc/fleet_manager/fleet_manager/adapters.py` — `move_feedback`(163행) 옆에 `fill_feedback`
- Modify: `pc/fleet_manager/fleet_manager/fleet_manager_node.py:1001-1003`
- Test: `pc/fleet_manager/test/test_node_arm_rules.py:126-139`

**Interfaces:**
- Consumes: Task 1 `FillBasket.Feedback.placed`, Task 2 `Manager.on_fill_feedback(..., placed)`
- Produces: `adapters.fill_feedback(feedback) -> tuple[str, str, int, dict[str, int]]` = `(arm_id, phase, placed_total, from_order_items(placed))`

- [ ] **Step 1: 시험 고치기** — `test_every_fill_feedback_reaches_the_core`의 기대값을 5개 인자로: `(7, "arm_left", "PICKING", 0, {})`, `(7, "arm_left", "PLACING", 1, {})`, `(7, "arm_left", "PLACING", 1, {})`. 새 시험 `test_fill_feedback_kinds_reach_the_core`: feedback `placed=[OrderItem(kind="apple", count=1)]`, `placed_total=1` 하나 → `(7, "arm_left", "PLACING", 1, {"apple": 1})`.
- [ ] **Step 2: 실패 확인** — `colcon build --symlink-install --packages-select fleet_core fleet_manager && source install/setup.bash && cd pc/fleet_manager && python3 -m pytest -q -p no:cacheprovider test/test_node_arm_rules.py` → 두 시험 FAIL.
- [ ] **Step 3: 구현** — `_on_fill_feedback`이 `self.core.on_fill_feedback(key[1], *adapters.fill_feedback(msg.feedback))`.
- [ ] **Step 4: 통과 확인** — `cd pc/fleet_manager && python3 -m pytest -q -p no:cacheprovider test` → 전부 PASS(기준 241 passed, 85 skipped + 새 1개).
- [ ] **Step 5: 커밋** — `feat(fleet_manager): FillBasket feedback placed를 코어에 넘김 (contract 1.5)`.

### Task 4: 가짜 작업대가 feedback `placed`를 채움

**Files:**
- Modify: `sim/fake_robots/fake_robots/fake_workcell_node.py:376-379`
- Test: `sim/fake_robots/test/test_ros_workcell.py:60-66`

**Interfaces:**
- Consumes: Task 1 `FillBasket.Feedback(placed=...)`, 같은 파일의 `order_items(counts: Counter) -> list[OrderItem]`(55행)

- [ ] **Step 1: 시험 더하기** — `test_items_from_both_arms_are_placed`에 `assert counts(fb[-1].feedback.placed) == {"A": 2, "C": 1}`와 `assert all(sum(counts(f.feedback.placed).values()) == f.feedback.placed_total for f in fb)`.
- [ ] **Step 2: 실패 확인** — `colcon build --symlink-install --packages-select fake_robots && source install/setup.bash && cd sim/fake_robots && python3 -m pytest -q -p no:cacheprovider test/test_ros_workcell.py` → FAIL(`placed`가 빔).
- [ ] **Step 3: 구현** — 잠금 안에서 `run.placed`의 복사본을 떠서 `FillBasket.Feedback(arm_id=arm, phase="PLACED", placed_total=total, placed=order_items(snapshot))`. phase `"PLACED"`가 contract 5개 값에 없는 것은 이번에 바꾸지 않는다(가짜 시나리오 판정이 이 값을 쓰는지 따로 확인할 일. 계획 밖).
- [ ] **Step 4: 통과 확인** — `cd sim/fake_robots && python3 -m pytest -q -p no:cacheprovider test` → 전부 PASS.
- [ ] **Step 5: 커밋** — `feat(fake_robots): 가짜 작업대 feedback에 종류별 담은 수 (contract 1.5)`.

### Task 5: 전체 확인

- [ ] **Step 1: 전체 빌드** — `colcon build --symlink-install` → 실패 없음.
- [ ] **Step 2: 시험 묶음** — central · fleet_core · fleet_manager · fake_robots 각 `python3 -m pytest -q -p no:cacheprovider test` → 모두 PASS. 브리지는 인터페이스 타입만 바뀌므로 `IFP_PG_DSN=service=ifp_test_admin env -u PYTHONPATH ~/venv/iponic/bin/python -m pytest pc/service_bridge/test -q`도 한 번 → PASS.
- [ ] **Step 3: 가짜 시나리오** — `tools/sim/run_scenarios.sh <스크래치 폴더>` → 11개 모두 판정 통과(5회차 마무리 시험과 같은 기준).
- [ ] **Step 4: 남은 일 기록** — 브랜치 끝에 커밋하지 않고 사용자에게 보고: 통과 수, Phody 쪽(K-S) 대기, D1 · D2.
