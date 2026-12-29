# 비상정지 주문 코어 · fleet(PR 차례 4) 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** fleet이 비상정지 값(`/safety/estop`)을 받아 새 goal을 막고, 하던 운반을 떨어진 `HELD(ESTOP)` 보류로 돌리며, `ESTOP` 결과를 실패로 세지 않고, 해제 뒤 PAUSE → RUN에서만 막음을 푼다. 정지 전에 만들어 두고 아직 보내지 않은 goal, 해제 · 모드 전환과 팔 결과가 엇갈리는 순서에서도 같은 결과를 낸다.

**Architecture:** 판단은 ROS 없는 `fleet_core`에 둔다. 주문 코어는 전역 막음(`_estop_block`, step을 멈춤)과 로봇별 "정지에 걸림"(`estop_caught`, 팔 보고를 정지 길로 보냄)을 나눠 둔다. 해제는 전역 막음만 풀고, 정지에 걸린 건의 판단은 팔 답 · 잃은 결과로 따로 끝난다. 교통 층은 막음 표시 하나(`_estop_hold`, 검사는 도우미 `_held(m)` 하나)로 goal을 막고, 정지 때 goal만 거두고 단계 · 목적지 · 길 · 점유는 둔다(해제 뒤 남은 길을 이어 감, 바구니 확인 대기 Pode는 제자리에서 판단을 기다림, v0.5). 결과 셈 제외는 입구 셋과 실패 처리 셋에서 본다. 매니저 입력 `set_estop(active)`는 `_input`으로 기록 · 재생되고, 정지 때 아직 내보내지 않은 goal 명령을 버린다. fleet 노드는 순수 모듈 `EStopBlock`(막음 · 풂 규칙 1 ~ 7)을 받아 게이트 `GATE_ESTOP` · 매니저 입력 · 전송 입구 막음을 잇는다.

**Tech Stack:** Python 3.12, ROS 2 Jazzy(rclpy), pytest, colcon.

**Spec:** `docs/superpowers/specs/2026-12-15-sprint7-estop-design.md` v0.2 — 5-1, 5-2(확정 `placed`만), 5-3(R2-09), 7장 ES-09 · ES-04(주문 코어), 8-2(완료 판정 제외), 10장 주문 코어 · fleet 줄과 v0.2 시험 다섯. 규칙 원문은 `reports/스프린트_7회차/개발요청_fleet_7회차_2026-12-15_AI용.md` 2-2 · RQ-F11. 사용자 결정 12-17(아래 "계획 판 기록" v0.2 줄).

**기준 커밋:** 처음 기준은 `dev`의 `98aba33`(PR #82 시험 모드 병합), **지금 기준은 `6220897`**(아래 v0.3). 코드 내용은 `cbc8583`과 같아 줄 번호를 그대로 쓴다(#73 contract 1.10 포함). 읽을 때는 `git -C /home/ane/dev_ws/roscamp-work show 98aba33:<경로>`.

**브랜치:** `feat/e-stop-core-fleet`. 작업 위치는 worktree `/home/ane/dev_ws/roscamp-work` 하나(빌드 링크 `~/iponic_ws/src/roscamp-repo-2`가 이곳을 가리킴). `origin/dev`에서 만들고, 마감 보완 PR 1이 먼저 병합됐으면 그 위. **리뷰:** 박정욱 님(fleet 파일 주인). `ci-ros` 라벨은 붙이지 않음(12-17 사용자, ROS CI 빌드 시간 초과 우려) — ROS 시험은 PR 전에 로컬에서 돌려 결과를 PR 본문에 적음.

**계획 판:** v0.5 (12-17 밤, 박정욱 님 회신 반영 — 판 기록은 문서 끝)

**v0.5 (12-17 밤 박정욱 님 회신, 사용자 "추천안대로 v0.5로"):** Task 1 · 2는 v0.4대로(`5846fec` · `262bc9b`). 회신 기준 둘(해제 뒤 첫 주문판 버림 P9, 늦은 팔 결과는 같은 보류 보고로 수량만 P11)은 확정. 바뀐 것은 Task 4 · 5와 P10 · P17 · P18, Q3.
- **멈춤 · 이어 가기(회신 1, P10 고침):** 정지 때 goal만 거두고 단계 · 목적지 · 길 · 점유 · 호출은 둠(통신 끊김과 같은 꼴). 풂 뒤 확인 대기가 아닌 Pode는 같은 길의 남은 부분을 다시 보냄. 해제 때 바구니 확인 대기(F-18, `release_checks`)가 된 Pode는 제자리에서 판단을 기다리고, 판단이 끝나면 지금 받은 길 끝 노드까지 간 뒤 대기 자리로 새로 짬(옛 목적지로 가지 않음, Critical 3). 그래서 급행 차선 한가운데 · 원호 위처럼 `_way`가 길을 못 짜는 자리에서도 멈추지 않음.
- **`_held(m)` 도우미(회신 2, P18):** 보류 검사를 `mode_wait` 자리마다 붙이지 않고 한 곳에 모음.
- **시험 둘(회신 3):** 60초 정지 뒤 막힘 표시 · `CLEAN_STUCK` · 격리 · 교착 경보 0, 급행 한가운데 · 원호 위 · W 진입 길에서 정지 → 해제 → 주문을 마침.
- **Q3 결정(회신):** 이어진 로봇이 `ESTOP`을 보고하면 `base_until`을 지움 → [치움]을 받음. 끊긴 채면 거절.
- **병합(회신 4):** 이 PR이 먼저 들어가도 됨. 박정욱 님 다음 동기화의 충돌(`cleaning.py` · `base.py` · `progress.py`)은 그분이 풂.

**v0.4 (12-17 밤 사용자 "세 가지 모두 진행"):** Task 1은 v0.3대로 끝남(`5846fec`). 아래를 더함(계획 판단 P13 ~ P16 넷, 시험은 각 Task Step 1).
- Task 2: 늦은 담기 결과는 결과를 잃을 때 옮긴 진행 수를 **대체**함(지금 C-02 격리 길도 함께 고침, P13). 교환 `ESTOP` 결과 뒤 `ArmFailedCmd` 0을 시험으로 고정(Task 1 검토).
- Task 4: 청소 로봇의 결과 잃음(`on_goal_lost` → `_clean_lost`)도 셈 제외(P16).
- Task 7: 전환 리셋은 받은 편지함 한 묶음을 다 처리한 뒤에만 판정(같은 묶음에서 `SystemMode`가 `EStop(true)`보다 먼저여도 정지가 먼저 반영, P14). 해제 뒤 늦은 판 여러 장은 새 장치 없이 시험 하나와 한계로(P15).
- 머리 · Task 10: `ci-ros` 라벨은 붙이지 않음(12-17 사용자). ROS 시험은 로컬에서 돌려 PR 본문에.

**v0.3 범위와 기준 (12-17 밤 사용자 결정 "추천안대로"):**
- 기준 코드는 `origin/dev` `6220897`(#79 Pode 비상정지 · #81 Pode 강제 입력 · 청소 로봇 작업 묶음 포함). 주문 코어 · 팔 · 매니저 · fleet 노드 · 교통 층 `calls.py` · `base.py` · `redock.py` · `api.py`는 `98aba33` 뒤 바뀌지 않아 줄 번호가 맞다. `results.py` · `progress.py` · `cleaning.py` · `watch.py` · `drive.py`는 바뀌었으니 Task 4에서 다시 확인(검토 기록 `참고사항/스프린트_7회차/검토_TT-120_ES-09_fleet_비상정지_2026-12-17.md` 2장).
- 12-18 5차 시험 5번에 쓰려고 **Task 0 ~ 7을 먼저** 한다. Task 8(관리 명령 거절 순서) · 9(의사 코드 문서) · 10의 Gazebo · 손 확인 · PR 본문은 12-18 시험 뒤. Task 10의 fleet_core 전체 · fleet_manager 시험 · 수집 검사 · ruff는 Task 7 뒤에 한 번 돌린다. Review Focus 1 ~ 4 · 7은 미루지 않는다.
- 12-18 시험판: 이 브랜치(병합 전)를 시험용 브랜치 `test/sprint7-testmode-real`에 #85 · #86 · `feat/e-stop-fake-arm`과 함께 합쳐 **시험 DB에서만** 쓴다(결정 3의 "격리된 시험 DB"). `dev` 병합 조건(결정 1)은 그대로.

## Global Constraints

- **병합 조건(결정 1):** `feat/e-stop-node`(estop 노드 · 대역 · 대역 선택 인자 · `estop_required` 전달)가 `dev`에 들어간 뒤에 병합한다. 대역 선택 인자는 이 PR에 넣지 않는다. 이 PR의 시험 실행(S · Gazebo · 손 시험)은 그 인자로 대역을 고른다. 실제 실행에는 발행기를 하나만 쓴다(대역과 실제 estop 노드를 함께 띄우지 않음).
- **코드 병합과 활성 배포를 나눔(결정 3):** 이 PR의 코드는 위 조건만 채우면 병합한다. 실제 사용(실제 망 · 정상 DB에서 fleet을 이 판으로 띄움)은 es04 마이그레이션(정상 · `_test` DB 둘)과 `feat/e-stop-bridge-web`이 들어온 뒤다. 그 전의 정지 시험은 격리된 시험 DB(다른 세션이 쓰지 않는 시험용 DB, 정상 DB 아님)에서만 한다. 표는 "다른 PR과의 순서".
- 시작 조건: 시험 모드 PR #82가 `dev`에 merge commit으로 들어감(확인됨, `98aba33`). R2-04 한 줄이 시험 모드가 만진 `_step_mode_switch`다. 마감 보완 PR 1(`feat/sprint7-close-followup`)이 먼저 들어왔으면 겹치는 파일은 없지만(브리지 · 화면만) Task마다 "병합 뒤 줄 번호 다시 확인"을 한다.
- 범위(설계 결정 5): `GATE_ESTOP` · `on_estop` · 한 줄 셋(R2-04 · R2-09 · R2-10) · 거절 순서 · RQ-F11, 그리고 codex 검토가 짚은 경합 순서 고침(Critical 1 ~ 3). **넣지 않음:** 가짜 팔(ES-08, 뒤 PR), 결정 1 묶음(락 길 · `LOCK_RELEASED` · F-36 ① · 시험 6, 끝 메모), 브리지 · DB(다른 PR: `feat/e-stop-bridge-web`), estop 노드 · 대역 · 실행 인자(다른 PR: `feat/e-stop-node`), `adapters.py`(12-2).
- contract 1.10 그대로. 판을 올리지 않음. `HOLD_ESTOP` · `REASON_ESTOP` 등은 1.10에 이미 있는 문자열 `"ESTOP"`을 씀(`ReportOrder.srv`에는 `HOLD_ESTOP` 상수가 없으니 문자열로). 인터페이스를 바꿔야 할 일이 생기면 멈추고 "사용자 확인 필요"로 보고.
- 새 사건 코드(`FleetEvent` code)는 만들지 않음(설계 3장 "넣지 않음"). 기존 코드(`ARM_LATE_RESULT` 등)와 로그 줄만.
- 화면에 보이는 글은 이 PR에 없음. 거절 사유 문구(`Reply` detail)는 영어 로그용 그대로.
- 원칙 "비상정지 중 로봇은 스스로 움직이지 않는다": 정지 · 값 모름 · 해제 뒤 PAUSE 동안 fleet이 **실제로 보내는** 새 이동 · 물러나기 · 도킹 · 주차 · 담기 · 교환 goal은 0. 정지 처리 전에 만들어 두고 아직 내보내지 않은 goal도 포함(Critical 1).
- 커밋: 구현자는 코드 · 시험 경로만 적어 `git add <경로>`(`-A` · `commit -a` 금지). `docs/설계/*` · `docs/superpowers/*` · `interfaces/*`는 이 PR에서 만지지 않음(만질 일이 생기면 작업 트리에 두고 보고 → 컨트롤러). 커밋 꼬리 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- 시험 명령(모두 `cd /home/ane/dev_ws/roscamp-work`에서):
  - fleet_core 한 파일: `source ~/venv/iponic/bin/activate && PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test/<파일> -q`
  - fleet_core 전체를 ROS 없이 **실행**(CI pytest 작업과 같은 조건, 수집만이 아님): `env -u AMENT_PREFIX_PATH -u PYTHONPATH bash -c 'source ~/venv/iponic/bin/activate; PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test -q'` 실패 0. 새 fleet_core 코드 · 시험이 실행 중에 rclpy를 불러오면 여기서 잡힘.
  - ROS 없는 수집 검사(service_bridge 쪽): `env -u AMENT_PREFIX_PATH -u PYTHONPATH bash -c 'source ~/venv/iponic/bin/activate; PYTHONPATH=pc/fleet_core:pc/service_bridge python -m pytest --collect-only -q pc/service_bridge/test'` 오류 0.
  - fleet_manager 시험(ROS 필요, CI는 ros 작업 · `ci-ros` 라벨일 때만): `source /opt/ros/jazzy/setup.bash && source ~/iponic_ws/install/setup.bash && source ~/venv/iponic/bin/activate && export ROS_DOMAIN_ID=77 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST; unset ROS_DISCOVERY_SERVER; PYTHONPATH=pc/fleet_core:pc/fleet_manager:$PYTHONPATH python -m pytest pc/fleet_manager/test/<파일> -q`. 도메인 6은 쓰지 않음. 두 pytest를 동시에 돌리지 않음.
  - 빌드: `cd ~/iponic_ws && colcon build --packages-select fleet_core fleet_manager`(`--symlink-install` 쓰지 않음, 저장소 안에서 빌드하지 않음).
  - ruff: `uvx "ruff==0.17.6" check <바뀐 py 파일>` 새 지적 0.

## Review Focus

1. **정지 전에 만들고 아직 보내지 않은 goal(Critical 1).** 같은 받은 편지함 묶음에서 로봇 상태 처리(`_to_parking` 등)가 goal을 만든 뒤 정지가 처리돼도 실제 전송 0. 보냈고 수락 전이면 늦은 수락 때 취소. 값 모름이면 팔 goal도 0. (Task 5 · 7 시험)
2. **해제 · 모드 전환이 팔 결과보다 앞섬(Critical 2).** `STOP → RELEASE → PAUSE → RUN → 보통 교환 성공`에서 자동 출고 0, 늦은 `ArmLost`는 `ARM_FAULT`가 아니라 `HELD(ESTOP)`. 정지와 모드 바뀜이 한 묶음에 와도 전환 리셋은 정지 판단과 출발 세대 보고가 끝난 뒤. (Task 2 · 5 · 7 시험)
3. **확인 대기 Pode가 옛 목적지로 다시 움직임(Critical 3).** (v0.5) 정지 때 goal만 거두고 단계 · 목적지 · 길 · 점유는 둠. 해제 때 판단 전 Pode도 확인 대기. 확인 대기 Pode는 [다시 투입] 전까지 새 goal 0이고, 그 뒤에는 옛 목적지가 아니라 받은 길 끝 노드 → 대기 자리로 감. 확인 대기가 아닌 Pode는 같은 길을 이어 가 도착함. (Task 4 · 5 시험)
8. **(v0.5, 회신 3) 길을 못 짜는 자리와 긴 정지.** 급행 차선 한가운데 · 원호 위 · W 진입 길에서 정지 → 해제 뒤 멈춰 서는 일 0, 주문을 마침. 60초쯤 정지해도 막힘 표시 · `CLEAN_STUCK` · 격리 · 교착 경보 0. (Task 4 · 5 시험)
4. **결과 셈 제외의 위치와 한계.** 팔 담기 · 교환 결과(사유 `ESTOP`)나 Pode `Dock` 실패가 fleet의 `active=true`보다 먼저 와도 `ARM_FAULT` · `DOCK_FAILED` 셈 · 재시도 · 자동 출고 0. 단 Dock 실패가 로봇 상태 `ESTOP`보다도 먼저 오면 셈(설계 7장 규칙 6 가설의 한계). 청소 · 이동 갱신 · 결과 모름 길도 제외. (Task 1 · 2 · 4 · 5 시험)
5. **해제 뒤 어떤 주문판을 세는지.** 받아들여졌고 이번 전환에서 쓸 수 있는 판만, 해제 뒤 첫 판은 버림, STOP도 PAUSE처럼 셈. (Task 6 · 7 시험)
6. **정지 중 관리자 조작.** [치움]은 `ESTOP` 보류로, 판단 전 운반 건 명령 거절, [수동 출고 완료] 거절, [다시 투입]은 보류 · 판단 전이면 거절. 강제 입력 · 충전 끝 · [복구]는 대상 → `ESTOP` → 나머지 순서. (Task 2 · 3 · 4 · 8 시험)
7. estop 노드 · 대역이 없는 실행(값 모름이 계속)에서는 새 goal 0이고 주문은 보류로 바뀌지 않음(규칙 1 · 2). 기존 노드 시험은 `EStop(active=false)`를 받아야 움직임. (Task 4 · 7 시험, 병합 순서는 "다른 PR과의 순서")

---

### Task 0 (컨트롤러): 브랜치와 문서

- [ ] `git -C /home/ane/dev_ws/roscamp-work status --short`가 비었고 지금 브랜치(`feat/sprint7-close-followup`)의 작업이 커밋 · push됐는지 확인. 남았으면 전환하지 않고 기다림(빌드 링크가 이 worktree 하나를 가리켜 브랜치를 하나만 쓸 수 있음). 작업 트리 파일은 그 PR의 것이니 읽기만.
- [ ] `git -C /home/ane/dev_ws/roscamp-work fetch origin` 뒤 `origin/dev`에 `98aba33`(시험 모드 병합)과 #73(contract 1.10)이 있는지 확인. `feat/e-stop-node` 병합 커밋이 있는지도 기록(없으면 브랜치 · 구현은 하되 PR 병합은 그 뒤).
- [ ] `git -C /home/ane/dev_ws/roscamp-work switch -c feat/e-stop-core-fleet origin/dev`.
- [ ] 이 계획과 설계 v0.2를 브랜치에 옮김(본 checkout `/home/ane/dev_ws/roscamp-repo-2`의 작업 트리에 있음). spec-reviewer · decision-scout → 사용자 확인 → `--mark` → 커밋 `docs: 비상정지 주문 코어 · fleet 계획`.
- [ ] `git -C /home/ane/dev_ws/roscamp-work grep -n "GATE_ESTOP\|HOLD_ESTOP\|set_estop" origin/dev -- pc/` 가 0줄인지 확인(다른 PR이 먼저 넣지 않았는지).
- [ ] `feat/e-stop-node`가 들어왔으면 대역 선택 인자의 이름(`fakes.launch.py` · `gz.launch.py` · `run_scenarios.sh` · `pc.launch.py`)과 `estop_required` 전달 길(`pc.launch.py` → `fakes.launch.py` → 로봇 노드 파라미터)을 적어 둠(Task 10 S · Gazebo · 손 시험에 씀). 아직이면 Task 10의 그 줄은 "미검증 — `feat/e-stop-node` 전".
- [x] (v0.3) `pode/pode_fsm/launch/pode_fsm.launch.py`의 `estop_required` 선언 · 노드 파라미터 전달은 #79로 `dev`에 들어옴(`pode_fsm.launch.py:30` · `:100`). 이 PR에서 할 일 없음.

### Task 1: 상수와 팔 작업의 `ESTOP` 결과

**Files:**
- Modify: `pc/fleet_core/fleet_core/common/commands.py` (`HOLD_*` :11-12 옆, `GATE_*` :241-243 옆, `ArmSwapResult` :390-393)
- Modify: `pc/fleet_core/fleet_core/traffic/mission.py` (로봇 상태 상수 :30-31 옆)
- Modify: `pc/fleet_core/fleet_core/arm/jobs.py` (`on_fill_result` :128-153, `on_swap_result` :155-174)
- Test: `pc/fleet_core/test/test_arm_estop.py` (새)

**Interfaces:**
- Produces: `HOLD_ESTOP = "ESTOP"`, `GATE_ESTOP = "estop"`, `RESULT_ESTOP = "ESTOP"`(commands), `ROBOT_ESTOP = "ESTOP"`(mission). `ArmSwapResult(robot, took_full, put_empty_done, reason: str = "")`.
- 팔 작업: 사유 `ESTOP`인 담기 결과는 `ArmFillResult`(reason `ESTOP`)만 내고 `_judge_fill`(:152)을 부르지 않으며 `r.last = None`(주문 쪽 `ArmFailedCmd`가 재시도로 이어지지 않음). 교환 결과는 늘 `reason`을 실어 보냄.

- [ ] **Step 1: 실패하는 시험** (`test_arm_jobs.py`의 틀을 따름)
  - `test_fill_result_estop_is_not_a_fault`: 담기 목표 → `on_fill_result(gid, False, {"A": 1}, {}, "ESTOP", uncertain={"B": 1})` → 나온 명령에 `ArmFault` · `ArmFillPaused` 0, `ArmFillResult.reason == "ESTOP"`, `FILL_FAILED` 사건 0. 이어 `ArmFailedCmd(robot)`를 넣어도 새 `FillCmd` 0(`r.last`가 비었음).
  - `test_swap_result_carries_reason`: `on_swap_result(gid, False, True, False, "ESTOP")` → `ArmSwapResult(..., reason="ESTOP")`.
  - `test_arm_state_estop_is_not_error`: `on_arm_state(arm, "ESTOP")` → `ArmFault` 0, 쥔 목표 취소 0(지금 그대로임을 고정).
  - `test_contract.py`가 새 상수를 보는지: `HOLD_ESTOP` ∈ contract `hold`, `RESULT_ESTOP`이 `MoveTo` · `Retreat` · `FillBasket` · `SwapBasket`의 `REASON_ESTOP` 값과 같음 — 기존 검사 틀에 한 줄씩 더함.
- [ ] **Step 2:** `PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test/test_arm_estop.py pc/fleet_core/test/test_contract.py -q` → 새 시험 실패(이름 없음).
- [ ] **Step 3: 구현** 위 Interfaces 그대로. `ArmSwapResult`를 만드는 다른 곳(`git grep -n "ArmSwapResult(" pc/`)은 기본값으로 그대로 둠.
- [ ] **Step 4:** 같은 명령 통과, `test_arm_jobs.py` · `test_arm_rules.py` · `test_fill_outcome.py`도 통과.
- [ ] **Step 5: 커밋** `feat(fleet_core): 비상정지 상수, 팔 결과 ESTOP은 고장 · 재시도로 세지 않음 (ES-09)`

### Task 2: 주문 코어 — 전역 막음, 정지에 걸린 건의 `HELD(ESTOP)` 한 번, 정지 중 조작

**Files:**
- Modify: `pc/fleet_core/fleet_core/orders/orchestrator.py` (`_RobotRecord` :131-147, `on_arm_report` :337-508 머리의 격리 분기 :368, `_on_late` :581-610, `on_force_ship` :660-696, `on_trip_command` :698-765의 격리 검사 :734-738 뒤, `on_robot_removed` :893-943, `on_manual_ship` :992-1030의 격리 검사 :1005-1007 뒤, `step` :1067, `_start_outbound` :1221, `_bind` :1240, 새 메서드는 `_judge_isolated` :612-658 아래)
- Modify: `pc/fleet_core/fleet_core/orders/recovery.py` (`on_reset` :94-128, `on_basket_checked` :146)
- Test: `pc/fleet_core/test/test_orders_estop.py` (새, helper는 `test_orders_isolated.py` · `test_orders_fill_ship.py` · `core_helpers.py`의 `make` · `bound` · `filling` · `at_outbound` · `fault_while_filling` · `codes`)

**Interfaces:**
- Consumes: Task 1 상수.
- Produces:
  - `OrderOrchestrator._estop_block: bool = False`, `on_estop_block(on: bool) -> None`: 전역 막음. `step`(:1067) 머리에서 막음이면 바로 돌아감(담기 · 교환 묻기 · 출고 호출 · 빈 바구니 받기 0). 값 모름 · 정지 · 해제 뒤 PAUSE 모두 이것으로 막음. 해제(`on_estop_block(False)`)는 이 칸만 풂(v0.1의 `on_estop_clear`를 바꿈).
  - `_RobotRecord.estop_caught: bool = False`: 이 Pode의 운반이 정지에 걸림. 켜져 있는 동안 그 로봇의 팔 보고는 `_estop_report`로 감. **해제로 지우지 않음**(Critical 2). 지우는 곳: `_bind`(:1240), `_start_outbound`(:1221, 새 일 시작), `on_basket_checked`(recovery :146), `on_robot_removed`(끝), `on_reset`(recovery, 로봇마다), `on_robot_reinstated`(기록을 새로 만듦, :945).
  - `on_estop() -> None`: `_estop_block = True`. 격리된 Pode(`rec.isolated`)와 수동 출고 대기(`_manual`) Pode는 건너뜀. 나머지 가운데 `rec.order` · `rec.stage` · `rec.outbound_goal` · `rec.asked`가 하나라도 있으면 `estop_caught = True`(쉬던 Pode는 건드리지 않음, P1). `rec.asked`가 `ASK_PAUSED` · `ASK_RESUME`이고 주문이 있으면 `ArmDropCmd(robot, True, oid, bound)`, `asked = ""`. 그다음 걸린 로봇마다 `_judge_estop(robot)`.
  - `_judge_estop(robot)`: `estop_caught`가 아니거나 `rec.asked`가 `ASK_FILL` · `ASK_SWAP`(팔 답을 기다림)이면 돌아감. 잃은 결과(`_lost`)는 기다리지 않음(결정 2, P2). 주문이 있으면 진행 수 → `placed`, `_holds.pop`, 이미 `_detached`가 아니면 `_DetachedHold(robot, HOLD_ESTOP, items, placed, missing, uncertain)` + `ReportOrderCmd(oid, robot, HELD, placed, remaining, "estop", HOLD_ESTOP)`, `rec.order = None`. 담은 수와 상관없이 같음(되돌림 `ORDER_REQUEUED` 길 없음). 꼬리(`held=""`, `basket=NONE`, `stage=""`, `outbound_goal=None`, `dispatch_*` 0). 끝에 `_match_calls()`.
  - `_estop_report(rec, report)`(`_isolated_report` :530-579와 같은 꼴):
    - `ArmFillResult`: `asked == ASK_FILL`이고 주문이 있을 때만 `placed` · `uncertain`을 더하고 `progress = {}`, `asked = ""`. `ArmFailedCmd` 안 냄.
    - `ArmFillPlaced`: 더하고 `ArmDropCmd`, `asked = ""`.
    - `ArmSwapResult`: `asked = ""`. 사유 · `took_full`과 상관없이 **출고하지 않음**, 바구니는 `NONE` 그대로, `ArmResetCmd` · `ReleaseCmd` 0(P6 확장).
    - `ArmFault` · `ArmDeclined`: `asked = ""`만(`held`를 두지 않음).
    - `ArmLost`: `asked`가 담기 · 교환이면 비우고 `_remember_lost`(늦은 수량을 받으려고).
    - `ArmFillPaused` · `ArmFillResumed`: 무시. `ArmFillProgress`는 보통 길.
    - 그다음 `_judge_estop`.
  - `on_arm_report` 머리: 격리 검사(:368) 다음에 `if rec.estop_caught or _estop_result(report)`. `_estop_result(report)` = 사유 `ESTOP`인 `ArmFillResult` · `ArmSwapResult`. 결과가 fleet의 정지보다 먼저 오면(Review Focus 4) 그 로봇에 `estop_caught = True`를 두고 이 길로.
  - **(v0.4, P13) 늦은 담기 결과는 옮긴 진행 수를 대체:** `_remember_lost`가 `_lost[goal_id]`에 그 순간의 `dict(rec.order.progress)`(그 목표의 마지막 진행 누적)를 함께 적음. 늦은 `FILL` 결과의 `placed`는 그 목표 몫 전체(지금 코어의 해석, `orchestrator.py:102-104` 주석 "결과 · 재시작 보고의 placed는 그 목표 몫 전체를 다시 실어 오므로". 액션 파일은 피드백 `placed`만 "누적"이라 적고 결과는 "확인된 담은 수"라 적음)이고 그 진행 수는 뒤이은 `ArmFault`(:468-471)나 `_judge_estop` · `_judge_isolated`가 이미 `placed`로 옮겼으므로, 더할 때 품목마다 `late - moved`를 더하고 합이 0 밑으로 내려가지 않게 함. 격리 길(지금 `_on_late` :597-601, C-02)과 정지 길(`_DetachedHold`) 둘 다. `uncertain`은 진행 수와 겹치지 않아 그대로 더함. `_lost.values()`를 `(robot, oid, bound)`로 견주는 곳(:625 등)은 새 칸에 맞춤.
  - `_on_late`(:581) 머리: 꺼낸 `_lost` 줄의 주문 id가 `_detached`에 있고 사유가 `HOLD_ESTOP`이면(결정 2, P11):
    - `FILL`: `placed`를 `h.placed`에, `uncertain`을 `h.uncertain`에 더함. `h.pending`이 비었으면 `ReportOrderCmd(oid, robot, HELD, h.placed, remaining, "estop late arm result", HOLD_ESTOP)`로 DB 수량을 고침(같은 상태 보고는 수량만 고치고 이력 줄 없음, `service_bridge/core/reports.py:115-135`). 버튼 보고를 기다리는 중이면 고치지 않음.
    - `SWAP`: 출고하지 않음(`took_full`이어도).
    - 둘 다 `EventOut("WARN", "ARM_LATE_RESULT", "... recorded for {oid}, not shipped: emergency stop hold", robot, oid)`. 격리 길(지금 코드)은 그대로.
  - 정지 중 관리자 조작(Important 3):
    - `on_trip_command`: 묶인 로봇이 `estop_caught`이면(판단 전, 주문이 아직 묶임) `(False, REJECT_ORDER_STATE, "{oid}: {robot} emergency stop, waiting for the arm answer")`. 격리 검사(:734-738) 바로 뒤라 팔 상태 모름 갈래(:755-764, `ArmDropCmd` · `_end_fill_by_command`)보다 먼저. 판단 뒤에는 `_detached` 길(:717)로 감.
    - `on_force_ship`: 판단 전에는 `_holds`에 없어 지금 코드대로 `FORCE_NOT_HELD`(:679). 바꾸지 않고 시험으로 고정.
    - `on_robot_removed`: `estop_caught`이고 주문이 묶였으면, 팔 작업 버리기(:908-910) · 진행 수 옮기기(:913-915) 다음에 `ROBOT_FAULT` · 되돌림 갈래 대신 `_judge_estop(robot)`(사유 `ESTOP`, 담은 수와 상관없이). 그 뒤 꼬리는 지금처럼, 끝에 `estop_caught = False`.
    - `on_manual_ship`: `estop_caught`이면 판단 앞뒤 모두 `(False, REJECT_ORDER_STATE, "{robot}: emergency stop hold, clear it with the hold buttons and reinstate")`. 바구니 · 호출 기록을 바꾸지 않고 `ManualShipReleaseCmd` 0.
  - 건드리지 않음(설계 5-1 4번): 격리 Pode, 이미 떨어진 보류, `_parked`, 접수됨, `_manual`.

- [ ] **Step 1: 실패하는 시험** (`test_orders_estop.py`. 시험마다 시작 상태를 먼저 단언: `rec.asked` · `rec.stage` · `rec.outbound_goal` · 나온 명령)
  - `test_on_estop_holds_transit_once`: 담기 성공 뒤 출고 호출 중(`asked == ""`, `outbound_goal`이 있음을 단언) → `on_estop()` → `ReportOrderCmd` `HELD` 한 번, `hold_reason == "ESTOP"`, `placed` = 담은 수, `rec.order is None`, `basket == NONE`, `outbound_goal is None`. `on_estop()` 한 번 더 → 보고 0.
  - `test_on_estop_holds_bound_nothing_placed`: 묶였고 첫 step 전(`stage == FILLING`, `asked == ""` 단언) → `HELD(ESTOP)` 한 번, `placed == {}`, `ORDER_REQUEUED` · `RECEIVED` 0.
  - `test_on_estop_paused_fill_drops_and_holds`: `ArmFillPaused`로 `asked == ASK_PAUSED` → `on_estop()` → `ArmDropCmd(isolated=True)` 하나 + `HELD(ESTOP)` 한 번.
  - `test_on_estop_converts_arm_fault_hold`: `fault_while_filling`으로 `_holds` ARM_FAULT(`asked == ""` 단언) → 사유만 `ESTOP`인 `HELD` 한 번, `_holds`에서 빠짐, `rec.held == ""`.
  - `test_on_estop_waits_for_fill_answer`: `filling()` 뒤 `asked == ASK_FILL` · `ArmFillCmd`가 나갔음을 단언 → `on_estop()` → 보고 0 → `ArmFillResult(reason="ESTOP", placed={"A": 2}, uncertain={"B": 1})` → `HELD(ESTOP)` 한 번, `placed["A"] == 2`, `ArmFailedCmd` · `ArmFillCmd` 0.
  - `test_on_estop_waits_for_swap_answer`: `at_outbound()` 뒤 `step` 한 번 더 → `asked == ASK_SWAP` · `ArmSwapCmd` 단언 → `on_estop()` → 보고 0 → `ArmSwapResult(took_full=True, reason="ESTOP")` → `HELD(ESTOP)` 한 번, `SHIPPED` · `PARTIAL` 0, `ArmFailedCmd` 0(v0.4: 팔 작업 층은 교환 `ESTOP` 뒤에도 `r.last`를 남겨 두므로 주문 쪽이 보내면 재시도가 됨, Task 1 검토).
  - `test_estop_result_before_estop_signal`: `on_estop()` 없이 `ArmFillResult(reason="ESTOP")`(시작 `asked == ASK_FILL` 단언)가 먼저 옴 → `ARM_FAULT` 보류 0, `ArmFailedCmd` 0, `HELD(ESTOP)` 한 번. 이어 `on_estop()` → 보고 0(합계 한 번). 교환(`ArmSwapResult(took_full=True, reason="ESTOP")`)도 같고 `SHIPPED` · `PARTIAL` 0.
  - `test_late_normal_swap_after_release_does_not_ship`(Critical 2, P6 확장): `asked == ASK_SWAP` → `on_estop()` → `on_estop_block(False)` → `on_order_board("PAUSE")` → `on_order_board("RUN")` → `ArmSwapResult(took_full=True, put_empty_done=True)`(사유 없음) → `SHIPPED` · `PARTIAL` 0, `HELD(ESTOP)` 한 번, `ArmResetCmd` · `ReleaseCmd` 0, `basket == NONE`.
  - `test_arm_lost_after_release_is_estop_not_arm_fault`(Critical 2): `asked == ASK_FILL` → `on_estop()` → `on_estop_block(False)` → `ArmLost` 다음 `ArmFault`(같은 차례, `arm/jobs.py:487-494` `_give_up`의 순서) → `HELD` 사유 `ESTOP` 한 번, `ARM_FAULT` 보고 0, `rec.held == ""`.
  - `test_on_estop_arm_result_lost`(설계 10장 이름): `asked == ASK_FILL`(진행 `{"A": 1}`) → `on_estop()` → `ArmLost` · `ArmFault` → `HELD(ESTOP)`, `placed == {"A": 1}`, `FillCmd` · `SwapCmd` · 출고 보고 0 → 같은 goal의 `ArmLate(FILL, placed={"A": 1})` → `HELD(ESTOP)` 한 번 더(v0.4: `placed["A"] == 1` — 늦은 결과의 1은 이미 옮긴 진행 1과 같은 누적. 늦은 결과가 `{"A": 2}`이면 `== 2`), `ARM_LATE_RESULT` 한 번, 출고 0. 교환 쪽: `ArmLate(SWAP, took_full=True)` → 출고 0. 버튼 보고를 기다리는 보류(`pending`)면 다시 보고 0(대조). 실제 시간 초과 길은 Task 5.
  - `test_isolated_late_fill_replaces_moved_progress`(v0.4, P13, 기존 C-02 길): 격리된 로봇, 진행 `{"A": 1}` → `ArmLost` · `ArmFault` → 늦은 `ArmLate(FILL, placed={"A": 1})` → `b.placed["A"] == 1`(지금 코드는 2). 늦은 결과 `{"A": 3}`이면 3, `{"A": 0}`이면 0. 품목 둘(진행 `{"A": 1, "B": 2}`, 늦은 결과 `{"A": 1, "B": 3}` → A 1 · B 3)과 `uncertain`이 그대로 더해짐도 함께. 기존 시험이 더하기 값을 고정하고 있으면 이 판정으로 고침.
  - `test_on_estop_leaves_isolated_parked_received_manual`: 격리 Pode의 주문, `_parked` 주문, 접수됨 주문, 수동 출고 대기 Pode → 보고 0, 격리 Pode는 격리 판단 그대로.
  - `test_estop_gate_withdraws_calls_and_arrival_does_not_bind`(Important 6): 접수됨 주문 + 빈 바구니 Pode → 열린 호출 `DispatchCmd`가 나갔음을 단언 → `on_dispatch_gate({GATE_ESTOP})` → `CancelDispatchCmd` → 거둔 호출의 도착 `on_dispatch_result(old_goal, True, "r1")` → `ORDER_BOUND` · `ASSIGNED` 0, `ReleaseCmd` 하나(`:308-313`). 이어 `step` 여러 번에도 `DispatchCmd` 0. 게이트를 비우고 `on_estop_block(False)` 뒤에야 새 호출 · 도착에 묶임.
  - `test_estop_block_step_sends_nothing`: `on_estop_block(True)`(값 모름) → 묶인 주문 · 출고 대기 · 빈 바구니 Pode에서 `step`이 `ArmFillCmd` · `ArmSwapCmd` · `DispatchCmd` 0, 보류 보고 0(값 모름은 보류로 바꾸지 않음). `on_estop_block(False)` 뒤 다시 냄.
  - `test_trip_commands_refused_while_estop_waits_for_arm`(Important 3): `asked == ASK_FILL`이고 작업대 막힘에 팔 상태 모름(`ARM_STATE_UNKNOWN`) → `on_estop()` → `force_partial` · `abort_trip` → `ORDER_STATE`, `ArmDropCmd` · `SHIPPED` · `PARTIAL` · `CANCELED` · `FILLING_PAUSE` 0. `force_ship`은 `FORCE_NOT_HELD`. 팔 답 뒤 `force_partial`은 떨어진 보류 길로 받음(보고만).
  - `test_remove_during_estop_wait_holds_estop`(Important 3): `asked == ASK_FILL`, 담은 수 0 → `on_estop()` → `on_robot_removed` → `ArmDropCmd` 하나, `HELD(ESTOP)` 한 번(`RECEIVED` · `ROBOT_FAULT` 아님) → 늦은 `ArmFillResult`가 와도 보고 0. 순서 바꿈: 팔 답 먼저(`HELD(ESTOP)`) → `on_robot_removed` → 보고 0, 사유 그대로.
  - `test_manual_ship_refused_for_estop_robot`(Important 3): 판단 전 · 판단 뒤 각각 `on_manual_ship` → `ORDER_STATE`, `ManualShipReleaseCmd` 0, `basket == NONE` 그대로. 정지에 걸리지 않은 쉬던 Pode는 지금 결과 그대로(대조).
- [ ] **Step 2:** `PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test/test_orders_estop.py -q` → 실패.
- [ ] **Step 3: 구현** 위 Interfaces.
- [ ] **Step 4:** 통과. `test_orders_isolated.py` · `test_orders_fill_ship.py` · `test_orders_gate.py` · `test_orders_detached.py` · `test_manual_ship.py` · `test_orders_recover.py`도 통과.
- [ ] **Step 5: 커밋** `feat(orders): 비상정지 때 진행 중 운반 건을 떨어진 HELD(ESTOP) 보류로, 해제와 따로 판단 (ES-04)`

### Task 3: `ESTOP` 보류에 되살린 보류 규칙 — R2-09 · 확정 `placed`만

**Files:**
- Modify: `pc/fleet_core/fleet_core/orders/recovery.py` (`has_revived_hold` :142-144, `_detached_command` :159-187의 :170, `_detached_applied` :199-223의 :209)
- Modify: `pc/fleet_core/fleet_core/orders/orchestrator.py` (`on_order_board` keep :248)
- Modify: `pc/fleet_core/fleet_core/manager.py` (`_reinstate_problem` :373, 문구 :389-390)
- Test: `pc/fleet_core/test/test_orders_estop.py`, `pc/fleet_core/test/test_reinstate_paths.py`

**Interfaces:**
- Produces: `_like_revived(order_id) -> bool` = `order_id in self._revived` 또는 `_detached[order_id].reason == HOLD_ESTOP`. 쓰는 곳 셋: `has_revived_hold`(R2-09 한 줄), `_detached_applied`의 `LATE_REPORT` 규칙(:209, 보류 유지), `on_order_board` keep(:248, 주문판에서 빠져도 보류를 잊지 않음).
- `has_revived_hold(robot)`: 위 셋째와 함께 "그 로봇이 `estop_caught`이고 주문이 아직 묶임(판단 전)"도 참(Important 3: 판단 전 [다시 투입]이 묶인 주문을 말없이 버리지 않게).
- `_detached_command` :170: `ESTOP` 보류면 `_count(h.placed)`만, 아니면 지금처럼 `_count(h.placed, h.uncertain)`. 담은 수 0인 `ESTOP` 보류의 `force_ship`은 지금 코드대로 `ORDER_STATE`("담은 것이 없음") 거절(Q6 결정 12-17).
- `_reinstate_problem` 문구: `"... still has a revived or estop hold"`.

- [ ] **Step 1: 실패하는 시험**
  - `test_reinstate_refused_with_estop_hold`(설계 10장 이름, `test_reinstate_paths.py`): 매니저로 운반 중 → `set_estop(True)`(Task 5 전이면 `orchestrator.on_estop()` 직접) → 확인 대기 표시 → `reinstate(robot, EMPTY)` 거절, `last_reinstate_reason`에 `estop hold`. **양성 대조**: 그 보류를 `requeue_trip`(0개) 또는 `force_ship`으로 정리 → `on_report_applied(oid, "APPLIED")` → 같은 Pode의 `reinstate`가 받아짐. **음성 대조**: 보류 없는 확인 대기 Pode는 처음부터 받아짐. 판단 전(`asked == ASK_FILL`) Pode의 `reinstate`도 같은 문구로 거절되고 묶인 주문이 그대로.
  - `test_estop_hold_counts_confirmed_placed_only`(`test_orders_estop.py`): `placed={"A": 0}`, `uncertain={"A": 1}`인 `ESTOP` 보류 → `force_partial`은 `ORDER_STATE`(지금 `ROBOT_FAULT`에서 1로 세는 것과 다름), `requeue_trip`은 받음. 같은 꼴의 `ROBOT_FAULT` 보류는 지금 결과 그대로(대조).
  - `test_estop_hold_buttons`(Important 6: 버튼마다 새 보류): (가) 담은 수 1 이상 → `force_ship` 받음(`SHIPPED` 또는 `PARTIAL`), (나) 1 이상 → `force_partial` 받음(`PARTIAL`, `FORCED_PARTIAL`), (다) 0 → `requeue_trip` 받음(`RECEIVED`), (라) 0 → `force_ship` `ORDER_STATE`(Q6), (마) 1 이상 → `requeue_trip` `ORDER_STATE`, (바) 버튼 하나를 받은 뒤 답 전(`pending`)에 다른 버튼 → `ORDER_STATE`. 모두 로봇 · 팔 명령 0.
  - `test_abort_trip_on_estop_hold`(Minor 2): `abort_trip`은 주문판에 그 id가 있으면 `FORCE_NOT_HELD`(:731), 주문판에서 빠졌으면 `FORCE_UNKNOWN_ORDER`(:732). 두 경우 모두 보류는 `_detached`에 남음(떨어진 보류 길 :717-718은 `force_partial` · `requeue_trip`만).
  - `test_estop_hold_late_report_keeps_hold`: 버튼 보고가 `LATE_REPORT`로 거절 → 보류 유지(되살린 보류와 같음). 다른 거절(`ROBOT_FAULT`와 같은 길)과 대조.
  - `test_estop_hold_survives_board_without_it`: 주문판에서 그 id가 빠져도 `_detached`에 남음(`keep`).
- [ ] **Step 2:** 두 파일 실행 → 실패.
- [ ] **Step 3: 구현** 위 Interfaces. 세 곳 말고 `_revived`를 보는 다른 곳(`git grep -n "_revived" pc/fleet_core`)은 바꾸지 않음(되살린 보류만의 규칙).
- [ ] **Step 4:** 통과. `test_orders_detached.py` · `test_orders_recover.py` · `test_orders_force_partial.py` · `test_orders_force_ship_removed.py` · `test_manager_recovery.py`도 통과.
- [ ] **Step 5: 커밋** `feat(orders): ESTOP 보류는 확정 수만 세고 남은 동안 [다시 투입] 거절 (R2-09)`

### Task 4: 교통 층 막음, 정지 때 goal만 거두고 이어 가기, `ESTOP` 결과 셈 제외

**Files:**
- Modify: `pc/fleet_core/fleet_core/traffic/zone/base.py` (`_dispatch_open` :62 옆에 `_estop_hold = False`, v0.5 도우미 `_held(m)` · `_plannable(m)`)
- Modify: `pc/fleet_core/fleet_core/traffic/zone/robots.py` (v0.5: `mode_wait` :184 옆에 `estop_stopped: bool = False`)
- Modify: `pc/fleet_core/fleet_core/traffic/zone/calls.py` (`set_dispatch_open` :66 옆에 `set_estop_hold`, `set_basket_check` :49, `on_dispatch` :97-115, `tick_pick` :148, eligibility :166-172, `_head_for` :203-222)
- Modify: `pc/fleet_core/fleet_core/traffic/zone/health.py` (v0.5: `_resume` :58-69에서 `_resume_route(m)`를 떼어 냄)
- Modify: (v0.5, 회신 2) mode_wait를 보는 자리 전부를 `_held(m)`로 — `6220897` 기준 `drive.py:32` · `:128`, `move_orders.py:116`, `watch.py:154`(`_to_parking`, step을 거치지 않는 길), `cleaning.py:1200` · `:1716` · `:1981`, `calls.py:167`. 구현 전에 `git grep -n "mode_wait" pc/fleet_core/fleet_core/traffic/zone`로 다시 뽑아 빠진 자리가 없게 함.
- Modify: `pc/fleet_core/fleet_core/traffic/zone/results.py` (`on_move_result` :40, `on_retreat_result` :59, `on_dock_result` :81-89, `on_goal_rejected` :106, `_settle_lost` :156, `_move_failed` :300, v0.4: `on_goal_lost` :146)
- Modify: `pc/fleet_core/fleet_core/traffic/zone/redock.py` (`_dock_failed` :23)
- Modify: `pc/fleet_core/fleet_core/traffic/zone/progress.py` (COMM_LOST 분기 :65 뒤)
- Modify: `pc/fleet_core/fleet_core/traffic/api.py` (Protocol에 `set_estop_hold`, docstring)
- Test: `pc/fleet_core/test/test_zone_estop.py` (새, `zone_harness.Harness`), `pc/fleet_core/test/test_traffic_api.py`

**Interfaces:**
- Produces: `set_estop_hold(hold: bool, stop: bool = False) -> None`.
  - `stop=True`(v0.5, 회신 1 "멈춤 · 이어 가기", P10): 모든 로봇에 `_cancel_goal`(goal_life :21-32) · `_stop_wanting`(base :197)만. **길(`route`) · 단계 · 목적지 · `docking_to` · 점유(`grants`) · `called` · 이름을 댄 dispatch는 그대로 둠**(통신 끊김 `_check_comm` · `_begin_recovery`(health :31-48)와 같은 꼴). 단계가 `TO_WORK` · `TO_OUTBOUND` · `TO_PARK` · `DOCKING`인 운반 Pode는 `m.estop_stopped = True`. `AT_STATION` · `PARKED`는 아무것도 바꾸지 않음. 청소 로봇은 v0.4대로 `_clean_on_stop`(모드 STOP과 같음). 통신이 끊긴 로봇도 취소 명령을 냄(P5).
  - 막음 동안(`_estop_hold`): `_held(m)`가 참이라 새 goal(이동 · 물러나기 · 도킹 · 주차 · order 늘리기) 0, eligibility false. `tick_pick`은 머리에서 바로 `return`해 아무것도 하지 않음(호출 배정 · `called` · `_redirect`를 그대로 둠 — 막음 동안 `_redirect`가 단계를 바꾸면 goal 없는 로봇의 길이 버려지므로). 이름을 댄 새 dispatch는 `DispatchResult(False, "ESTOP")`. 로봇 상태 `ROBOT_ESTOP`이면 막음과 별개로 eligibility false(규칙 6).
  - `set_estop_hold(False)`(풂): `estop_stopped`인 로봇마다 `_resume_route(m)`(위치로 지나간 칸을 다시 맞추고 `route.sent = route.done`, `_reset_stall`. `health.py` `_resume`에서 떼어 내 둘이 함께 씀, `_resume`은 `health.comm = ""` + `_resume_route`). 그 가운데 `basket_check`가 꺼진 로봇은 `estop_stopped = False` → 다음 `step`이 남은 길을 다시 보냄(`DOCKING`이면 Dock을 다시 냄, 통신 끊김 복구와 같음). `basket_check`가 켜진 로봇(해제 때 F-18 대상, Task 7 `release_checks`)은 `estop_stopped`를 두어 제자리에서 판단을 기다리고, 이름을 댄 dispatch가 있으면 `DispatchResult(goal_id, False, robot, "ESTOP")`로 끝내고 `m.dispatch = None`.
  - 기다림 끝(`set_basket_check(robot, False)`, [다시 투입] · 바구니 확인으로): `estop_stopped`이면 `_resume_route(m)` → `estop_stopped = False` → 단계가 `TO_WORK` · `TO_OUTBOUND` · `DOCKING`이면 `_head_for(m, TO_PARK, None)`. 옛 목적지로 가지 않고(Critical 3), 다음 일은 `_redirect`가 정함.
- `estop_stopped`를 지우는 곳(v0.5, 규격 검토): 풂(`set_estop_hold(False)`, 확인 대기 아님) · 기다림 끝(`set_basket_check(robot, False)`) 둘에 더해, [치움](`confirm_clear`, health :72 — 길을 버리므로 함께 `False`)과 격리(`_fail`, base :203 — `health.fault`가 있는 동안 goal을 내지 않으니 표시를 남길 까닭이 없음). [다시 투입](`reinstate`, health :149)은 `Robot`을 새로 만들어 기본값으로 지워짐. 모드 전환은 교통 층 리셋이 없고 정지 중이면 막음이 남아야 하므로 지우지 않음. 시험: `test_estop_release_resumes_or_waits`에 매개변수로 [치움] → [다시 투입] 뒤 `estop_stopped` 거짓 · 새 goal은 대기 자리로를 더함.
- `_held(m) -> bool`(v0.5, 회신 2, P18) = `m.mode_wait or m.manual_hold or self._estop_hold or (m.estop_stopped and m.basket_check)`. 위 Files의 mode_wait 자리를 모두 이것으로 바꿈(지금 `mode_wait or manual_hold`인 자리와 `mode_wait`만 보는 청소 자리 모두). 청소 로봇에는 `manual_hold` · `estop_stopped`가 켜지지 않으므로 청소 자리의 동작은 `_estop_hold`가 더해진 것만 다름(막음 동안 청소 새 goal 0, 막힘 시간 `:1981`을 세지 않음). 자리마다 뜻(새 goal을 내지 않음 · 기다림 · 막힘 시간을 세지 않음)이 그대로인지 확인.
- `_head_for`(calls :203) 한 줄(v0.5, 회신 1 "취소로 다른 곳에 가야 하면 지금 정해진 길의 끝 노드까지 간 뒤 새로 짬"): goal이 없어도 길이 남았고 `not self._plannable(m)`이면 길을 버리지 않고 goal이 있을 때처럼 `del m.route.edges[m.route.granted:]` · `m.route.stale = True`. 그러면 `_drive`(drive :94)의 `_switch`가 새 길을 못 짜는 동안 받은 길 끝 노드까지 간 뒤 거기서 새로 짬. `_plannable(m)` = `_way`(goals :70)가 길을 짤 수 있는 자리(경유 전용이 아닌 노드 위, 또는 `SHARED` 구역 안), `_way`의 두 조건을 떼어 냄.
- (v0.5, Q3 결정) progress의 `elif state == ROBOT_ESTOP:` 갈래에서 `m.base_until = 0.0`도 함. 이어진 로봇이 `ESTOP`을 보고하면 서 있는 것이 확실하므로 [치움]이 `clear_moving`으로 거절되지 않음. 끊긴 채면 보고가 오지 않아 거절 그대로.
- `_estop_excused(m) = self._estop_hold or m.report.robot_state == ROBOT_ESTOP`.
- `_estop_result(m, goal_id)`: `m.goal`의 id가 같으면 `_forget_goal(m)`(goal · move_order · arrival_by를 지우고 route.sent를 되돌림), `m.move_order.before`의 id가 같으면 `before = None`. 단계는 건드리지 않음(v0.5: 정지에도 단계 · 길은 그대로, `_forget_goal`이 되돌린 `route.sent`로 풂 뒤 남은 길을 다시 보냄). 실패 · 도착으로 보지 않음.
- **(v0.3) 청소 로봇 갈래가 결과 함수 맨 앞에 생김(`6220897`):** `on_move_result`의 `_clean_turn_result`(집 칸 앞 바로 서기) · `_clean_routed`(운반 경로를 쓰는 청소 로봇), `on_dock_result`의 청소 로봇 집 칸 도킹(`_clean_result(..., "DOCK_FAILED")`), `on_retreat_result` · `on_goal_rejected` · `on_goal_not_sent`의 `_clean_routed` 조건. 그래서 아래 제외 판단은 **각 함수의 첫 줄, 청소 로봇 갈래보다 먼저** 둔다. 청소 로봇이면 `_estop_result` 대신 청소 쪽 goal만 잊고(청소 실패 · 미룸 셈 0, `CLEAN_*` 경고 0) 돌아감 — 이름은 구현자가 정함. `on_dock_result`는 v0.2의 "`_active` 다음"이 아니라 첫 줄.
- 결과 셈 제외 위치(Important 4):
  - 입구 셋: `on_move_result` · `on_retreat_result`는 첫 줄에서 `reason == RESULT_ESTOP`이면 `_estop_result`로 끝냄 — 청소 `_clean_result`(:43 · :61), 이동 갱신 `_old_goal_result`(:45) · `_order_result`(:51), 결과 모름 `_past_unknown`(:48 · :64)보다 먼저. `on_goal_rejected`는 첫 줄에서 `_estop_excused(m)`이면 `_estop_result`로 끝냄 — 청소 `_clean_rejected`(:108) · `_update_unclear`(:111)보다 먼저. `on_dock_result`는 `_active`(:83) 다음, `_past_unknown`(:84) 앞에서 `not success and _estop_excused(m)`이면 `_clear_goal(m)`만.
  - 실패 처리 셋(다른 길로 들어오는 것까지 막음): `_move_failed`(:300) · `_dock_failed`(redock :23) · `_settle_lost`(:156, 결과 모름 기한의 `_fail(ROBOT_TIMEOUT)` 포함) 머리에서 `_estop_excused(m)`이면 `_forget_goal(m)` 뒤 돌아감. `_judge_arrival`의 `NOT_AT_TARGET`도 `_move_failed`를 거치므로 함께 막힘.
- 정지에 걸린 Dock 목표(규칙 6): `stop=True`가 goal을 지우므로 정지 중 · 해제 뒤 늦게 온 실패는 `_active`(:34)가 버림. 따로 "정지에 걸린 목표" 집합을 두지 않음(P3). **한계:** Dock 실패가 fleet의 `true`와 로봇 상태 `ESTOP`보다 모두 먼저 오면 그때는 정지 근거가 없어 `DOCK_FAILED`로 셈(설계 7장 규칙 6 가설의 한계, PR 본문에 적음).
- **(v0.4, P16)** `on_goal_lost`(:146) 첫 줄: 청소 로봇 갈래(`_clean_lost` :148 → `cleaning.py:1928`. 활성 집 칸 Dock이면 `_settle_lost`를 거치지 않고 실패를 셈, :1832-1837)보다 먼저 `_estop_excused(m)`이면 청소 쪽 goal만 잊고 돌아감.
- progress: `elif m.health.comm == COMM_LOST:` 뒤에 `elif state == ROBOT_ESTOP:` — 위치만 받고 추적 · 막힘 감시 · 청소 보고는 하지 않음.

- [ ] **Step 1: 실패하는 시험** (`test_zone_estop.py`, `TROUBLE = ("GOAL_STALLED", "GOAL_RETRY", "GOAL_FAILED", "ROBOT_ISOLATED")`은 `test_mode_wait.py`에서 가져옴. 시험마다 시작 때 실제 활성 goal id(`m.goal.id`가 나간 명령의 `goal_id`와 같음) · 단계를 먼저 단언)
  - `test_estop_cancels_three_moving_robots`(RQ-F11 U ①, v0.5): 운반 중 3대 → `set_estop_hold(True, stop=True)` → 세 대 `CancelCmd`, `goal is None`, **길 · 단계 · 목적지 · 쥔 구역은 정지 전과 같음**, `estop_stopped`, 이후 `run` 몇 초에 새 goal 0, eligibility false. 이어 세 대가 사유 `ESTOP` 결과를 보냄 → `codes`에 `TROUBLE` 0.
  - `test_estop_release_resumes_or_waits`(Critical 3, v0.5): A는 확인 대기 아님(빈 바구니로 작업대 호출에 응해 가는 중, 이름을 댄 dispatch 있음), B는 출고대로 가는 중(`TO_OUTBOUND`, `MoveCmd` 나감), C는 출고대 Dock 중(`DOCKING`, `DockCmd` 나감) → 정지 → B · C만 `set_basket_check(True)` → `set_estop_hold(False)` · 배정 열림 → (A) 첫 goal의 길이 정지 전 남은 길과 같고 목적지 같음, 끝내 도착 · `DispatchResult` 성공. (B · C) `run` 여러 초에 `MoveCmd` · `DockCmd` 0, 이름을 댄 dispatch는 `DispatchResult(False, "ESTOP")` 한 번. 이어 B · C `set_basket_check(False)` → 다음 goal의 목적지가 옛 출고대가 아님(대기 자리 · 주차).
  - `test_estop_mid_lane_resume_and_replan`(v0.5, 회신 3 ②, 매개변수 셋: 급행 차선 한가운데 · Q2 → Q1 원호 위 · W 진입 길): 지도(`zone_harness`가 쓰는 site)에서 그 자리를 지나는 길로 Pode를 보내 그 자리에서 정지(앞 둘은 `_plannable` 거짓을 단언, 자리 이름 · 구역은 docstring에). (가) 확인 대기 없이 풂 → 같은 목적지에 도착, 작업대면 `DispatchResult` 성공. (나) 확인 대기 → 풂 → `set_basket_check(False)` → 받은 길 끝 노드까지 간 뒤 대기 자리 · 주차로 새로 짜 도착. 둘 다 길을 못 짜 서 있는 틱이 이어지지 않음(goal 없는 채 몇 초 0).
  - `test_long_estop_no_alarms`(v0.5, 회신 3 ①): 운반 Pode 셋(하나는 다른 Pode가 쥔 구역을 기다리는 중)과 청소 로봇 하나가 일하는 중 → 정지 → 상태 `ESTOP` 보고를 이어 주며 시계를 60초 넘김 → 풂 → `run` 몇 초 → 사건에 `GOAL_STALLED` · `DEADLOCK_SEEN` · `ROBOT_ISOLATED` · `CLEAN_STUCK` 0, 막힘 표시(`_blocked`)에 새 항목 0, `health.fault` 없음. 정지 없이 같은 차례에서 하나를 실제로 막으면 경보가 남(대조, 시험이 경보를 볼 수 있음을 확인).
  - `test_held_covers_mode_wait_sites`(v0.5, 회신 2): `mode_wait`만 켠 로봇과 `_estop_hold`만 켠 경우가 `_to_parking` · order 늘리기 · `_leave_standby` · 청소 새 goal에서 같은 결과(새 goal 0).
  - `test_estop_result_before_hold_not_counted`: 막음 없이 이동 결과 `success=False, reason="ESTOP"` → `TROUBLE` 0, 실패 셈 0.
  - Dock 실패 넷(Important 4, 모두 실제 활성 Dock id로):
    - `test_dock_failure_normal_counts`(대조): 막음 · 상태 `ESTOP` 없이 실패 → `dock_tries` 1 늘어남.
    - `test_dock_failure_after_robot_estop_state_not_counted`: 상태 `ESTOP` 보고 → 같은 id 실패 → `dock_tries` 그대로, 재시도 · 격리 0.
    - `test_dock_failure_during_hold_dropped`: `set_estop_hold(True, stop=True)` → 옛 id 실패 → `_active`가 버림, `dock_tries` 그대로.
    - `test_dock_failure_after_release_not_counted`(설계 10장 이름): 정지 → `set_estop_hold(False)`(해제 직후) → 옛 id 실패 → `dock_tries` 그대로, 재시도 · 격리 0.
    - `test_dock_failure_before_any_estop_sign_counts`(한계 고정): 상태 `IDLE`에서 실패 → 셈 → 그 뒤 상태 `ESTOP` · 막음이 와도 이미 센 수는 그대로. docstring에 "가설의 한계, 설계 7장 규칙 6".
  - `test_estop_exclusion_paths`(Important 4, 매개변수): 청소 로봇 이동 결과 `ESTOP` → 청소 실패 셈 0 · `_clean_result` 안 탐 / (v0.3) 청소 로봇 집 칸 Dock 실패(막음 중 · 상태 `ESTOP`) → 청소 실패 · `DOCK_FAILED` 셈 0 / (v0.3) 바로 서기 goal 결과 `ESTOP` → 바로 서기 실패로 적지 않음 / (v0.3) `_clean_routed` 청소 로봇의 이동 결과 `ESTOP` → `TROUBLE` 0 / 이동 갱신 대기(`move_order.before` 있음) 중 결과 `ESTOP` → `ORDER_UPDATE_REJECTED` 0 / 결과 모름(`result_lost_at`) 뒤 막음 중 기한 지남 → `ROBOT_TIMEOUT` 격리 · `GOAL_RESULT_LOST` 0 / 상태 `ESTOP`에서 goal 거절 → `GOAL_FAILED` 0 / 도착 확인 기한(`arrival_by`) 지남 + 상태 `ESTOP` → `NOT_AT_TARGET` 0.
  - `test_unknown_value_sends_no_goal`(규칙 2, Review Focus 7): `set_estop_hold(True)`(stop 없음)로 시작 → 빈 바구니 Pode 호출 · 주차 복귀(`_to_parking`) · 청소 로봇 일(v0.3: `_clean_send`의 집 칸 Dock · 우회 · 돌아가기 포함) 모두 goal 0, 하던 goal은 취소하지 않음. `set_estop_hold(False)` 뒤 goal이 나감.
  - `test_estop_robot_not_eligible`: 막음 없이 로봇 상태 `ESTOP` → eligibility false, 상태가 `IDLE`로 돌아오면 true.
  - `test_estop_state_progress_quiet`: 상태 `ESTOP`인 로봇에 막힘 감시 · `GOAL_STALLED` 0, 위치는 갱신.
  - `test_remove_during_estop_not_refused`(설계 12장 D-03 · 5-1의 "정지 중 [치움]은 받음" 가정, Minor 1, Q3 — v0.5에서 출처 바로잡음: 설계 4-3은 해제 · 락 명령 절): 실제 `MoveOrder` goal과 피드백(`on_move_feedback`)을 넣은 뒤 통신 끊김으로 `_hold_base`(order_answers :249-255)가 `base_until`을 앞으로 두게 함(`m.base_until > now` 단언) → 정지. (가) 로봇이 다시 이어져 상태 `ESTOP`을 보고 → [치움](`confirm_clear`) 판단이 무엇인지 고정. 설계 가설은 "받음". (나) 보고 없이(끊긴 채) → `clear_moving`으로 거절이 맞음(대조). 매니저 쪽에서 받으면 `on_robot_removed`가 불리는지(주문 코어 보고로)도 확인. (v0.5, Q3 결정) (가)는 받음(`ESTOP` 보고가 `base_until`을 지움), (나)는 거절.
  - `test_traffic_api.py`: 매니저가 부르는 `set_estop_hold`가 `TrafficApi`에 있음(기존 검사가 자동으로 잡는지 확인, 아니면 한 줄).
  - `test_cleaner_lost_during_estop_not_counted`(v0.4, P16): 청소 로봇이 집 칸 Dock 중 로봇 상태 `ESTOP` → `on_goal_lost`(결과 잃음) → 그 뒤 `set_estop_hold(True, stop=True)` → 청소 실패 · 미룸 셈 0, `CLEAN_*` 경고 0. 정지 근거 없이 온 잃음은 지금처럼 셈(대조).
- [ ] **Step 2:** `PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test/test_zone_estop.py pc/fleet_core/test/test_traffic_api.py -q` → 실패.
- [ ] **Step 3: 구현** 위 Interfaces. `on_run_mode` STOP(:84)은 바꾸지 않음(통신 끊긴 로봇만 취소하는 지금 규칙은 모드 정지용).
- [ ] **Step 4:** 통과. `test_mode_wait.py` · `test_zone_failures.py` · `test_zone_result_lost.py` · `test_zone_goal_life.py` · `test_zone_recovery.py` · `test_zone_basket_check.py` · `test_zone_cleaning.py`도 통과(v0.5: `test_zone_recovery.py`는 `_resume_route`를 떼어 낸 뒤에도 같아야 함). 그다음 `pc/fleet_core/test` 전체 한 번.
- [ ] **Step 5: 커밋** `feat(traffic): 비상정지 막음 — 새 goal 0, 정지 때 goal만 거두고 풂 뒤 이어 감, ESTOP 결과 · 정지에 걸린 Dock 실패는 세지 않음 (ES-09)`

### Task 5: 매니저 입력 `set_estop`, 내보내지 않은 goal 버림, 전환 대기 조회, 확인 대기 지킴

**Files:**
- Modify: `pc/fleet_core/fleet_core/manager.py` (`set_dispatch_gate` :440 옆, `has_revived_hold` :482 옆, `set_basket_check` :488, `tick` :609-639는 바꾸지 않음)
- Modify: `pc/fleet_core/fleet_core/orders/orchestrator.py` (`_step_idle` :1115-1148의 빈 바구니 받기 조건 :1145-1146, `on_robot_reinstated` :945, 조회 `estop_hold_robots` · `estop_undecided` 새로)
- Modify: `pc/fleet_core/fleet_core/orders/recovery.py` (`on_basket_checked` :146)
- Test: `pc/fleet_core/test/test_manager_estop.py` (새, `test_manager.py`의 `make` · `report` · `SITE`, `test_manager_recovery.py`의 `_replay`)

**Interfaces:**
- Produces: `FleetManager.set_estop(active: bool | None) -> None`. `_input("set_estop", active)`로 기록. `True` · `False` · `None` 밖이면 `_reject`.
  - `True`: `orchestrator.on_estop()` → `traffic.set_estop_hold(True, stop=True)` → `_pump()` → `_drop_unsent_goals()`.
  - `None`: `traffic.set_estop_hold(True)` → `orchestrator.on_estop_block(True)` → `_pump()`. 팔 길(담기 · 교환 묻기)도 막음(Critical 1).
  - `False`: `traffic.set_estop_hold(False)` → `orchestrator.on_estop_block(False)` → `_pump()`.
- `_drop_unsent_goals()`(Critical 1): `self._out`(아직 `tick()`이 내보내지 않은 출력)에서 `MoveCmd` · `MoveOrderCmd` · `DockCmd` · `RetreatCmd` · `FillCmd` · `SwapCmd`를 뺌. 뺀 `FillCmd`는 `self.arm.on_fill_result(gid, False, {}, {}, RESULT_ESTOP)`, `SwapCmd`는 `self.arm.on_swap_result(gid, False, False, False, RESULT_ESTOP)`로 끝내고 `_pump()`(주문 코어가 `_estop_report`로 판단). 로봇 goal은 교통 층이 이미 `_cancel_goal`로 잊었고, 그 id의 `CancelCmd`는 남겨도 노드에서 아무 일도 없음(`goal_tracker.py:65-71` `cancel`, 보낸 적 없는 키). 같은 입력 안의 일이라 기록 · 재생 결과가 같음.
- `FleetManager.hold_robots() -> frozenset[str]` = `orchestrator.estop_hold_robots()` = 사유 `ESTOP`인 `_detached`의 `robot` ∪ `estop_caught`이고 주문이 아직 묶인(판단 전) Pode. 조회만, 기록하지 않음. 해제 때 판단 전이던 Pode도 확인 대기가 됨(Critical 3).
- `FleetManager.switch_waits() -> str`(Critical 2): 전환 리셋을 미룰 까닭, 없으면 `""`. ① `orchestrator.estop_undecided()`(판단 전 Pode 이름들)가 있으면 `"estop hold waits for the arm answer on pode1"`, ② `self._out`에 `ReportOrderCmd` · `ReportTripCmd`가 남았으면 `"order reports not taken out yet"`. 조회만.
- 바구니 확인 대기 지킴: `orchestrator.on_basket_check(robot, on)` + `_checking` 집합. `_step_idle`의 빈 바구니 받기는 `robot not in self._checking`일 때만. `on_basket_checked` · `on_robot_reinstated`에서 뺌. `set_basket_check`가 교통 층 다음에 이것도 부름.

- [ ] **Step 1: 실패하는 시험** (시험마다 시작 상태를 먼저 단언: 나간 goal id, `traffic.available`, 묶인 주문)
  - `test_set_estop_replays`: 입력 차례(`set_estop(None)` → 주문 · 운반 → `set_estop(True)`(버림 포함) → 결과 → `set_estop(None)` → `set_estop(False)`)를 기록하고 `_replay`로 다시 돌려 명령 열이 같음. `set_estop("yes")`는 `_reject`, 상태 변화 0.
  - `test_goal_made_then_stop_sends_nothing`(Critical 1): 로봇 상태 입력 하나로 `_to_parking`(또는 이름을 댄 출고 호출)이 `MoveCmd`를 만들고 그것이 `core._out`에 있음을 단언(아직 `tick()` 전) → `set_estop(True)` → 다음 `tick()` 출력에 그 로봇의 `MoveCmd` · `MoveOrderCmd` · `DockCmd` · `RetreatCmd` 0. 같은 꼴로 팔 모드가 맞은 담기의 `FillCmd`가 `_out`에 있을 때 → `set_estop(True)` → `tick()`에 `FillCmd` 0, `HELD(ESTOP)` 한 번(`ESTOP` 결과로 판단).
  - `test_unknown_value_blocks_arm_goals`(Critical 1): 작업대에 선 Pode에 주문이 묶인 채 `set_estop(None)` → `tick` 여러 번에 `FillCmd` · `SwapCmd` 0, 보류 보고 0.
  - `test_arrival_then_stop_and_stop_then_arrival`(Critical 1): (가) 출고대 Dock 성공(실제 활성 id)으로 `SWAPPING` → `set_estop(True)` → `HELD(ESTOP)` 한 번, 새 `DispatchCmd` · `ORDER_BOUND` 0. (나) `set_estop(True)` 먼저 → 옛 Dock id의 성공이 늦게 옴 → 버려짐(`SWAPPING` 0, `DispatchResult` 성공 0), `HELD(ESTOP)` 한 번, 새 배정 0.
  - `test_estop_dock_and_arm_results_not_counted`(RQ-F11 U ②): 운반 중 Pode의 Dock `success=false`, 담기 · 교환 결과 `ESTOP` → `DOCK_FAILED` 셈 0 · `ARM_FAULT` 보류 0 · 자동 출고 0. 결과가 `set_estop(True)`보다 먼저 와도 같음(두 순서를 매개변수로, Dock은 상태 `ESTOP` 보고가 먼저인 순서). StandBox는 fleet에 클라이언트가 없어 해당 없음(`grep StandBox pc/fleet_core pc/fleet_manager` 0건을 시험 docstring에 적음).
  - `test_lost_fill_by_real_timeout`(Important 2): 담기 goal이 나감(`FillCmd` id 단언) → `set_estop(True)` → 시계를 `fill_timeout_s` 넘게 → `tick`(취소 · `ROBOT_TIMEOUT`) → `robot_timeout_settle_s` 넘게 → `tick`(`_give_up`: `ArmLost` · `ArmFault`) → `HELD(ESTOP)` 한 번, `ARM_FAULT` 0, Pode `held` 없음 → 같은 id의 늦은 `on_fill_result(gid, True, {"A": 1}, {})` → `HELD(ESTOP)` 다시 보고 한 번(`placed`가 늘어남, 사유 `ESTOP`), `ARM_LATE_RESULT` 한 번. 합계: `HELD` 보고 두 번, `SHIPPED` · `PARTIAL` 0, `FillCmd` · `SwapCmd` 0.
  - `test_lost_swap_by_real_timeout`(Important 2): 교환 goal이 나감 → `set_estop(True)` → 같은 시간 초과 길 → `HELD(ESTOP)` 한 번 → 늦은 `on_swap_result(gid, True, True, True, "")`(보통 성공) → 출고 0, 바구니 `NONE`, `ArmResetCmd` · `ReleaseCmd` 0.
  - `test_estop_restart_with_lost_arm_result`(RQ-F11 U ③, Important 2): 담기 중 `set_estop(True)`, 팔이 결과를 내지 않아 시간 초과 길로 `HELD(ESTOP)`. 재시작은 실제 복구 결과로 둘: (가) 그 보고가 브리지에 들어갔음 → 새 매니저에 `recover_trips`로 그 보고의 상태 · 사유 · 담은 수 그대로 `HELD`(`ESTOP`) → 되살린 보류, `has_revived_hold` 참. (나) 보고가 나가기 전에 fleet이 꺼짐 → 브리지 Hello가 바꾼 상태(`service_bridge/core/hello.py:94-130` `_hold_active`: `FILLING` · `TRANSPORTING` → `HELD`(`FLEET_RESTART`), `ASSIGNED` → `RECEIVED`)로 `recover_trips`. 시험 도움 함수 `after_hello(status)`가 그 규칙을 옮김(fleet_core 시험은 service_bridge를 불러오지 않음, 출처 줄을 docstring에). 둘 다 `set_estop(None)` → `set_estop(False)` → `FillCmd` · `SwapCmd` · 출고 보고 0.
  - `test_release_pause_run_dispatches_unchecked_first`(RQ-F11 U ⑧, Review Focus 3): 두 Pode 중 하나만 `set_basket_check(robot, True)`(바구니 `NONE`) → `set_estop(False)` · 게이트 비움 → 확인 대기가 아닌 Pode만 묶이고 호출받음, 확인 대기 Pode는 출고대 · 작업대 호출 0. `reinstate(robot, EMPTY)` 뒤에야 그 Pode도 배정.
  - `test_stop_on_lane_then_order_finishes`(v0.5, 회신 3 ②의 매니저 쪽, `test_estop_mid_lane_resume_and_replan`과 같은 자리 셋을 매개변수로): 주문이 묶인 Pode가 그 자리를 지나는 중 `set_estop(True)` → `HELD(ESTOP)` → `set_estop(None)` · 그 Pode `set_basket_check(True)`(Task 7 RELEASE가 하는 일) → `set_estop(False)` → 그 Pode goal 0 → 보류 정리(Task 3 버튼 가운데 주문을 다시 대기로 돌리는 것) · [다시 투입](바구니 `EMPTY`) → 같은 주문이 다시 묶여 끝내 `SHIPPED`. 확인 대기가 아닌 빈 Pode가 같은 자리에서 정지 → 풂이면 하던 호출을 마침(대조).
  - `test_hold_robots_includes_undecided`(Critical 3): `asked == ASK_FILL`인 Pode → `set_estop(True)` → 해제 시점 `hold_robots()`에 들어감 → 팔 답 뒤에도 들어감(`_detached`) → 보류 정리 · 답 승인 뒤 빠짐.
  - `test_switch_waits_reports_unsent_and_undecided`(Critical 2): 판단 전 → `switch_waits()`가 비지 않음 → 팔 답이 와서 `HELD` 보고가 `_out`에 있음(아직 `tick()` 전) → 비지 않음 → `tick()` 뒤 `""`.
  - `test_reinstate_refused_with_estop_hold`의 매니저 쪽(Task 3에서 직접 부른 곳을 `set_estop(True)`로 바꿈).
- [ ] **Step 2:** `PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test/test_manager_estop.py -q` → 실패.
- [ ] **Step 3: 구현** 위 Interfaces. 재생 도구는 저장소 루트 `tools/replay.py`(:106-125)가 입력 이름으로 `getattr(core, entry["in"])`를 부르므로 `set_estop`이 그대로 재생되는지 확인(바꿀 것 없으면 시험만).
- [ ] **Step 4:** 통과. `test_manager.py` · `test_manager_recovery.py` · `test_input_reject.py` · `test_record_head.py` · `test_reinstate_paths.py` · `test_zone_basket_check.py`도 통과.
- [ ] **Step 5: 커밋** `feat(fleet_core): 매니저 입력 set_estop(기록 · 재생), 정지 때 내보내지 않은 goal 버림, 전환 대기 조회 (ES-09)`

### Task 6: 막음 · 풂 판단 `EStopBlock`(순수 모듈)

**Files:**
- Create: `pc/fleet_manager/fleet_manager/estop_block.py`
- Test: `pc/fleet_manager/test/test_estop_block.py` (새)

**Interfaces:**
- Produces: `class EStopBlock` — 칸 `value: bool | None`(None = 아직 모름), `blocked: bool`, `_released: bool`, `_paused: bool`, `_seen: int`(해제 뒤 센 판 수).
  - `says_stop -> bool` = `value is not False`(관리 명령 `ESTOP` 거절, Task 8).
  - `blocks_goals -> bool` = `blocked or value is None`(노드 전송 입구 막음, Task 7).
  - `on_value(active: bool) -> str`(Minor 1):
    - `True`: 정지 중(`blocked and not _released`)이면 `""`(LATCHED 재연결의 같은 값, estop 노드가 다시 켜져 낸 새 `stamp`도 같음 — 주문 보고 · 취소를 되풀이하지 않음). 아니면 `blocked = True`, `_released = _paused = False`, `_seen = 0`, `"STOP"`(처음 정지, 해제 뒤 새 정지).
    - `False`: `blocked and not _released`면 `_released = True`, `_seen = 0`, `"RELEASE"`. 정지를 본 적이 없고 처음 받은 값이면 `"CLEAR"`. 그 밖(같은 값 다시)은 `""`.
  - `on_board(run_mode: str) -> bool`(Important 1): `_released`일 때만 봄. `_seen += 1`. 첫 판(`_seen == 1`)은 세지 않음(P9). `PAUSE` · `STOP`이면 `_paused = True`. `_paused` 뒤 `RUN`이면 `blocked = _released = _paused = False`, `True`(풂). `RUN` → `RUN`은 풀지 않음(규칙 7). 노드가 어떤 판을 넘기는지는 Task 7.
  - `forget_pause() -> None`: `_paused = False`(R2-10, 전환 리셋).
- Produces: `release_checks(transport: Iterable[str], hold_robots: frozenset, pose_of: Callable[[str], pose | None], stale: Callable[[str], bool], outside_rest_spot: Callable[..., bool]) -> set[str]` = `hold_robots`에 있는 운반 Pode ∪ 위치가 없거나 오래된 운반 Pode ∪ 지금 위치가 쉬는 자리 밖인 운반 Pode(`open_trips.py:126` `outside_rest_spot`). 첫 위치(`fleet_manager_node.py:1309`)는 쓰지 않음(설계 7장 해제 뒤 다시 투입 판정).

- [ ] **Step 1: 실패하는 시험** (ROS 없이 도는 순수 시험이지만 fleet_manager 패키지라 CI는 ros 작업에서만 돎)
  - `test_never_stopped_never_blocks`(규칙 1): `on_value(False)` → `"CLEAR"`, `blocked` false.
  - `test_unknown_says_stop`: 새 객체 `says_stop` · `blocks_goals` true, `blocked` false(규칙 2: 새 goal만 막음은 노드가 `set_estop(None)`으로).
  - `test_release_then_pause_then_run`(규칙 3): STOP → RELEASE → 판 `PAUSE`(첫 판, 버림) → `PAUSE` → `RUN` 풂. 같은 차례에서 첫 판 뒤 곧바로 `RUN`이면 풀지 않음.
  - `test_first_board_after_release_not_counted`(P9): STOP → RELEASE → `PAUSE`(첫 판) → `RUN` → 풀지 않음.
  - `test_board_before_release_not_counted`(규칙 3): STOP 중 `on_board("PAUSE")` → RELEASE → 판 둘(`RUN` · `RUN`) → 풀지 않음.
  - `test_pause_stop_run_releases`(Important 1): RELEASE → 첫 판 → `PAUSE` → `STOP` → `RUN` 풂. `STOP` → `RUN`(PAUSE 없이)도 풂.
  - `test_same_true_again_is_nothing`(Minor 1): STOP 중 `on_value(True)` 두 번 → `""` 두 번.
  - `test_new_stop_after_release_forgets_pause`(규칙 4, Minor 1): RELEASE → 첫 판 → `PAUSE` → `on_value(True)` → `"STOP"` → RELEASE → 첫 판 → `RUN` 풀지 않음.
  - `test_same_run_keeps_block`(RQ-F11 U ⑥, 규칙 7): 해제 뒤 `RUN`만 계속 와도 `blocked` 유지.
  - `test_forget_pause`(R2-10 순수 면): RELEASE → 첫 판 → `PAUSE` → `forget_pause()` → `RUN` 풀지 않음, 다시 `PAUSE` → `RUN` 풂.
  - `test_release_checks_*`: 보류 로봇 · 위치 없음 · 오래됨 · 쉬는 자리 밖 각각 들어가고, 쉬는 자리 안 · 최신 위치 · 보류 없음은 빠짐. 청소 로봇은 넣지 않음.
- [ ] **Step 2:** fleet_manager 시험 명령으로 → 실패(모듈 없음).
- [ ] **Step 3: 구현**. rclpy · 메시지를 불러오지 않음.
- [ ] **Step 4:** 통과.
- [ ] **Step 5: 커밋** `feat(fleet_manager): 비상정지 막음 · 풂 판단 모듈 (규칙 1 ~ 7)`

### Task 7: fleet 노드 연결 — `GATE_ESTOP`, 전송 입구 막음, R2-04 · R2-10, 전환 리셋 대기, 쥔 팔 goal

**Files:**
- Modify: `pc/fleet_manager/fleet_manager/fleet_manager_node.py` (`_create_interfaces` :285, 게이트 초기 :370-384, `_start_mode_switch` :584-593, `_reset_for_switch` :595-628, `_step_mode_switch` :630-646, `_on_order_board` :704-713, `_dispatch` :1364-1399, `_held_arm_goals` 처리 :1406-1459)
- Modify: `pc/fleet_manager/README.md` (:12 구독 목록에 `/safety/estop` 한 줄)
- Modify: `pc/fleet_manager/test/conftest.py` (공용 helper), `pc/fleet_manager/test/test_node_wiring.py`(FakeWorld `World` :70), 그 밖에 진짜 노드로 goal을 기대하는 시험(아래 Step 3)
- Test: `pc/fleet_manager/test/test_mode_switch_node.py`, `pc/fleet_manager/test/test_node_estop.py` (새, `test_mode_switch_node.py` fixture · `finish_recovery` · `everyone_reports` · `rest_spot` · `spy` · `hello_and_epoch`를 따름)

**Interfaces:**
- 구독: `self.create_subscription(EStop, name("estop"), <inbox _post → _on_estop>, self._qos("estop"), callback_group=inbox)` — `system_mode` 구독(:382-384)과 같은 꼴. 노드가 켜질 때 `core.set_estop(None)`(규칙 2).
- `_on_estop(msg)`: `self._estop.on_value(msg.active)`의 답으로
  - `"STOP"`: `self._gate.add(GATE_ESTOP)` → `core.set_dispatch_gate(self._gate)` → `core.set_estop(True)` → `_held_arm_goals`를 모두 꺼내 `core.on_fill_result(gid, False, {}, {}, "ESTOP")` · `core.on_swap_result(gid, False, False, False, "ESTOP")`로 끝내고 버림(`_drop_held_arm_goal` :1447과 같은 꼴, 취소 명령 없음).
  - `"RELEASE"`: `core.set_estop(None)` → F-18 대상 `release_checks(...)`(Task 6, `core.hold_robots()`)마다 `core.set_basket_check(robot, True)`.
  - `"CLEAR"`: `core.set_estop(False)`.
  - `""`: 아무것도 안 함.
  - 로그 한 줄(INFO). 새 사건 코드 없음.
- 전송 입구 막음(Critical 1): `_dispatch`(:1364) 머리에서 goal 명령(`MoveCmd` · `MoveOrderCmd` · `DockCmd` · `RetreatCmd` · `FillCmd` · `SwapCmd`)이고 `self._estop.blocks_goals`면 보내지 않음. 로봇 goal은 `self.core.on_goal_not_sent(robot, goal_id)`(교통 층이 goal을 잊음, P12), 팔 goal은 `core.on_fill_result` · `core.on_swap_result`(사유 `ESTOP`). ERROR 로그 한 줄(코어가 막음 중 goal을 낸 것이라 버그). 코어 쪽 버림(Task 5)이 먼저 막고 이것은 마지막 입구.
- `_release_arm_goals`(:1418)는 `self._estop.blocks_goals`면 보내지 않음(쥔 goal이 정지 뒤 새로 생기는 경우).
- `_on_order_board`(:704-713, Important 1): 
  ```
  accepted = self.core.on_order_board(adapters.order_board_mode(msg), adapters.order_board_orders(msg))
  if accepted:
      self._switch.on_board(time.monotonic())
      usable = self._switch.board_usable()
      if usable:
          self._open_trips.on_board(adapters.board_ids(msg))
      if usable and self._estop.on_board(adapters.order_board_mode(msg)):
          self._gate.discard(GATE_ESTOP); self.core.set_dispatch_gate(self._gate); self.core.set_estop(False)
  ```
  세는 판 = 주문 코어가 받아들였고 이번 전환에서 쓸 수 있는(`board_usable`, 전환 중이면 이번 central 동기화 뒤) 판, 해제 뒤에 이 콜백으로 새로 받은 것만(보관한 판을 다시 읽지 않음), 해제 뒤 첫 판은 버림(P9). 운영 상태는 `adapters.order_board_mode(msg)`(= `msg.run_mode`).
- `_reset_for_switch`(:595-628)에 `self._estop.forget_pause()` 한 줄(R2-10). `GATE_ESTOP`은 지우지 않음(규칙 5).
- 전환 리셋 대기(Critical 2): `_switch_can_reset() -> bool` = `self._reports.idle() and not self.core.switch_waits()`. `_start_mode_switch`(:589)의 `self._reports.idle()`과 `_step_mode_switch`(:633)의 `self._reports.idle()`을 이것으로 바꿈. 기다리는 동안 `switch_waits()`의 까닭을 INFO 로그로 한 번. 경고 사건은 지금처럼 `MODE_SWITCH_INCOMPLETE "report queue not empty"` 하나(`mode_switch.py:92`).
- **(v0.4, P14)** 리셋 판정은 받은 편지함 한 묶음을 다 처리한 뒤에만 함. `_start_mode_switch`는 전환 시작만 적고, 리셋 · Hello는 `_step_mode_switch`가 그 틱의 입력을 모두 처리한 뒤 `_switch_can_reset()`으로 판정. 그래서 같은 묶음에서 `SystemMode`가 `EStop(true)`보다 먼저 있어도 정지가 먼저 반영됨. 묶음 경계를 넘어 정지가 리셋 뒤에 오면 그 정지는 리셋된 주문을 잡지 않음(정상).
- `_step_mode_switch` :644: `not self.core.dispatch_gate` → `not (self.core.dispatch_gate - {GATE_ESTOP})`(R2-04). 배정은 닫힌 채.

- [ ] **Step 1: 실패하는 시험** (시험마다 정지 전에 실제로 goal이 나갔고 움직이던 것을 먼저 단언)
  - `test_switch_completes_during_estop`(설계 10장 이름, `test_mode_switch_node.py`): 전환 시작 → `EStop(active=true)` → 전환 조건이 갖춰짐 → `MODE_SWITCHED`가 해제 **전에** 나옴, `core.dispatch_gate`에 `GATE_ESTOP`이 남음, 새 goal 0.
  - `test_switch_waits_for_other_gates_during_estop`(Important 6): 위와 같되 `GATE_RECOVERY`가 남음 → `MODE_SWITCHED` 0. 되살리기가 들어가면 그때 나옴.
  - `test_estop_gate_survives_switch`(설계 10장 이름, `test_mode_switch_node.py`): STOP → RELEASE → 출발 모드 판(첫 판 · PAUSE) → 전환(리셋) → 도착 모드 판 RUN → 막음 유지(`GATE_ESTOP` 남음). 도착 판 PAUSE → RUN에서 풂.
  - `test_switch_reset_waits_for_estop_decision`(Critical 2, v0.4 P14: 받은 편지함 순서 `EStop(true)` → `SystemMode`와 `SystemMode` → `EStop(true)` 두 가지로 매개변수): 담기 goal이 팔 답을 기다리는 중 → 받은 편지함에 `EStop(true)`와 새 `SystemMode`를 함께 넣고 틱 한 번 → `reset_orders`(spy) 0, `HELD` 보고 아직 0 → 팔 결과(사유 `ESTOP`) → 다음 틱 `HELD(ESTOP)`이 보고 대기열에 들어가 옛 epoch로 나감 → 답 승인 → 리셋 · Hello → 되살리기 → `MODE_SWITCHED`, `GATE_ESTOP` 남음. `FLEET_RESTART` 보류 · `ASSIGNED → RECEIVED`로 바뀐 건 0.
  - `test_release_then_run_late_swap_not_shipped`(Critical 2): 교환 goal이 팔 답을 기다림 → STOP → RELEASE → 판 둘(PAUSE) → RUN(풂) → 교환 보통 성공(`took_full=True`) → `SHIPPED` · `PARTIAL` 보고 0, `HELD(ESTOP)` 한 번.
  - `test_board_counting_rules`(Important 1, 매개변수): (가) 해제 전에 받은 PAUSE 판이 마지막 · 해제 뒤 새 판 없음 → 해제 뒤 RUN 판 둘에도 풀지 않음(보관 판을 다시 세지 않음), (나) 전환 중 이번 central 동기화 전에 받은 PAUSE 판(`board_usable` 거짓) → 세지 않음, (다) 해제 뒤 RUN 판만 되풀이 → 막음 유지, (라) 해제 → 첫 판 → PAUSE → RUN → `GATE_ESTOP` 빠지고 goal이 나감, (마) 해제 직후 첫 판이 PAUSE(늦게 온 판으로 침) → 그다음 RUN → 막음 유지, (마′, v0.4 P15) 해제 뒤 늦은 판 셋(RUN · PAUSE · PAUSE, 정지 중 [작업 중지]를 누른 경우) → 막음 유지, 그 뒤 새 RUN → 풂, (바) 주문 코어가 거절한 판은 세지 않음.
  - `test_goal_made_then_stop_in_one_batch`(Critical 1): 로봇 상태 메시지(대기 자리로 비키는 `_to_parking`을 일으킴)와 `EStop(true)`를 같은 받은 편지함 묶음에 넣고 틱 한 번 → 그 로봇 move 액션 `send_goal_async` 0.
  - `test_sent_then_stop_then_late_accept_cancels`(Critical 1): goal을 보냈고 수락 전(GoalTracker pending) → STOP → 늦게 수락 → 그 handle의 `cancel_goal_async`가 한 번 불림(`goal_tracker.py:38-42` `accepted`).
  - `test_arm_goal_blocked_at_dispatch`(Critical 1): 팔 모드가 이미 맞아 `_arm_goal_or_hold`가 바로 보낼 담기 goal → 값 모름에서 `_dispatch`에 들어옴 → fill 액션 `send_goal_async` 0, 코어에 사유 `ESTOP` 결과가 감.
  - `test_release_pause_sends_no_goal`(RQ-F11 U ⑦, `test_node_estop.py`): 운반 중 3대(정지 전 goal이 나감을 단언) → STOP → RELEASE → 판 PAUSE → 몇 틱 동안 MoveTo · Dock · Retreat goal 0. 쉬는 자리 밖 · 위치 오래됨 · 보류가 있는 · 판단 전 Pode에만 확인 대기 표시, 나머지는 없음.
  - `test_estop_drops_held_arm_goal`(Review Focus 2 · P6): 팔이 모드를 맞추는 중이라 들고 있던 담기 goal → STOP → 그 goal이 보내지지 않고 사라짐, 해제 · PAUSE · RUN 뒤에도 보내지지 않음, 주문은 `HELD(ESTOP)`.
  - `test_no_estop_value_no_goal`(Review Focus 7): EStop을 한 번도 내지 않은 노드 → 주문이 와도 goal 0, 보류 보고 0. `EStop(false)` 하나로 움직임.
  - `test_estop_stop_once_per_value`(Minor 1): 같은 `active=true`(같은 `stamp`) 재수신 → 보고 · 취소 0. 정지 중 새 `stamp`의 `true`(estop 노드 다시 켬) → 보고 · 취소 0. 해제 → 판 → PAUSE → 새 `stamp`의 `true` → `core.set_estop(True)` 한 번 더 → 해제 → 첫 판 → RUN → 막음 유지.
- [ ] **Step 2:** fleet_manager 시험 명령으로 두 파일 → 실패.
- [ ] **Step 3: 구현** 위 Interfaces. 기존 노드 시험 고침:
  - `conftest.py`에 `estop_clear(node)` helper. 시험 세계가 `/safety/estop`에 LATCHED로 `EStop(active=False)`를 냄(P8, 실제 구독 길을 지나게).
  - `test_node_wiring.py`의 `World`(:70)가 시작 때 `EStop(active=False)`를 LATCHED로 냄. `test_an_order_goes_through_fill_and_swap_to_its_report`(:288)가 다시 통과해야 함.
  - `git grep -ln "FleetManagerNode\|fleet_manager_node" pc/fleet_manager/test` 13개 파일(`test_node_recovery.py` · `test_goal_result_lost.py` · `test_ask_clear.py` · `test_node_arm_rules.py` · `test_mode_switch_node.py` · `test_node_order.py` · `test_node_admin.py` · `test_mode_wiring.py` · `test_node_wiring.py` · `test_system_mode.py` · `test_node_recovery_stub.py` · `test_report_flush.py` · `test_node_inbox.py`) 가운데 goal · 묶기를 기대하는 시험에 helper를 붙임. MagicMock core(`test_node_order.py`)는 `set_estop` · `switch_waits`(`""`를 돌려줌) 호출만 맞으면 됨.
- [ ] **Step 4:** fleet_manager 시험 전체 통과(`pc/fleet_manager/test`).
- [ ] **Step 5: 커밋** `feat(fleet): 비상정지 구독과 GATE_ESTOP, 전송 입구 막음, 전환 완료 판정에서 제외 · 전환 리셋은 정지 판단 뒤 (R2-04 · R2-10)` (README 한 줄 포함)

### Task 8: 관리 명령 거절 순서 — 대상 → `ESTOP` → 나머지

**Files:**
- Modify: `pc/fleet_manager/fleet_manager/admin.py` (`judge_target` :83-86, `judge_test_only` :89-94)
- Modify: `pc/fleet_manager/fleet_manager/fleet_manager_node.py` (`_on_fault_resolved` :757, `_on_charge_end` :771-783, `_on_force_input` :785-797, `_on_resume_arm` :799-825)
- Modify: `pc/fleet_core/fleet_core/arm/jobs.py` (`on_resume_arm` :244-248 옆에 조회 `resume_known`)
- Test: `pc/fleet_manager/test/test_admin.py`, `pc/fleet_manager/test/test_node_admin.py`, `pc/fleet_core/test/test_arm_estop.py`

**Interfaces:**
- Produces: `judge_estop(codes, allowed, robot, estop: bool) -> Reply` = `judge_target` 다음 `estop`이면 `Reply(False, codes.ESTOP, "emergency stop is on or not known yet")`. `judge_test_only(codes, allowed, robot, system_mode, estop=False)`: 대상 → `ESTOP` → `NOT_TEST_MODE`.
- `ArmJobs.resume_known(target) -> bool`: `on_resume_arm`의 대상 판단(:245-248, 작업대 서버 ∪ `_server_of`의 팔)과 같음. 조회만.
- 쓰는 곳(Important 7):
  - `charge_end` · `force_input`: `judge_test_only(..., estop=self._estop.says_stop)`. `force_input`은 `kind`와 상관없이 `CLEAR`도 `ESTOP`(`ForceInput.srv` 응답 주석 "비상정지 중 · 값 모름이면 CLEAR까지 ESTOP").
  - `fault_resolved`: `judge_estop`(P4).
  - `resume_arm` `judge`(:805-816): ① `self.core.arm.resume_known(target)`가 거짓이면 지금 답 그대로 `NOT_FOUND`(`arm/jobs.py:248`), ② `self._estop.says_stop`이면 `ESTOP`, ③ 앞 [복구]의 `set_pause`가 남았으면 `NOT_READY`(:807-811), ④ `core.on_resume_arm`. `ESTOP`을 ③ 위에 둠.
  - `set_lock`(`judge_set_lock` :70)은 바꾸지 않음(열린 질문 Q2).
- 같은 요청 번호는 `AdminCommands._once`(admin :127-136)가 첫 답을 돌려줌. 바꾸지 않고 시험으로 고정.
- `codes.ESTOP`은 contract 1.10 `request_rejected`에 있음(`contract.yaml:63`). `test_contract.py`의 상수 검사에 걸리면 이름이 맞는지만 봄.

- [ ] **Step 1: 실패하는 시험**
  - `test_admin.py`: `judge_test_only(codes, {"pode1"}, "nope", "NORMAL", estop=True)` → `UNKNOWN_TARGET`. `("pode1", "NORMAL", estop=True)` → `ESTOP`(`NOT_TEST_MODE`보다 먼저). `("pode1", "TEST", estop=True)` → `ESTOP`. `estop=False`면 지금 결과 그대로.
  - `test_arm_estop.py`: `resume_known`이 서버 이름 · 팔 이름은 참, 모르는 이름은 거짓(`on_resume_arm`의 `NOT_FOUND`와 같은 판단).
  - `test_node_admin.py`(RQ-F11 U ④, Important 7, 경우마다 **새 요청 번호**, 로봇 · 팔 서비스 호출 수를 셈):
    - 값 모름 · 정지 중 각각: 모르는 대상 → `UNKNOWN_TARGET`(`force_input` · `charge_end` · `fault_resolved`), `NOT_FOUND`(`resume_arm`) / NORMAL에서 `force_input` · `charge_end` → `ESTOP` / TEST에서 → `ESTOP` / `force_input` `kind=CLEAR` → `ESTOP` / 앞 [복구]의 `set_pause`가 남은 채 `resume_arm` → `ESTOP`(`NOT_READY` 아님) / `fault_resolved` → `ESTOP`. 모두 로봇 호출 0.
    - 해제(`false`) 뒤: NORMAL이면 `NOT_TEST_MODE`, 앞 요청이 남은 `resume_arm`은 `NOT_READY`.
    - 같은 요청 번호 재전송: 정지 중 거절된 번호를 해제 뒤 다시 보내도 첫 답(`ESTOP`) 그대로, 로봇 호출 추가 0. 받아진 번호를 정지 뒤 다시 보내도 첫 답(받음) 그대로, 로봇 호출 추가 0.
- [ ] **Step 2:** 세 파일 → 실패.
- [ ] **Step 3: 구현** 위 Interfaces.
- [ ] **Step 4:** 통과. `test_node_admin.py` 기존 시험이 값 모름 때문에 `ESTOP`으로 바뀌면 Task 7 helper를 붙임(기대값을 바꾸지 않음).
- [ ] **Step 5: 커밋** `feat(fleet): 관리 명령 거절 순서 대상 → ESTOP → NOT_TEST_MODE · NOT_READY (IR-72)`

### Task 9: 주문 코어 의사 코드 문서 줄

**Files:**
- Modify: `pc/fleet_core/fleet_core/orders/pseudocode.md` (§5 고장 처리 · §6 복구)

- [ ] §5에 "비상정지": 전역 막음(`on_estop_block`, 값 모름 · 정지 · 해제 뒤 PAUSE에 step 멈춤)과 정지에 걸림(`estop_caught`, 해제로 지우지 않음)을 나눔, 팔 답만 기다리고 잃은 결과는 기다리지 않음, 담은 수와 상관없이 떨어진 `HELD(ESTOP)` 한 번, 늦은 결과는 수량만 다시 보고하고 출고하지 않음(보통 교환 결과 포함), [치움]은 `ESTOP` 보류로, 쉬던 Pode의 바구니는 그대로. §6에 "`ESTOP` 보류는 되살린 보류 규칙(다시 투입 거절 · `LATE_REPORT` 보류 유지 · 주문판에서 빠져도 유지), 확정 `placed`만 셈, 전환 리셋은 정지 판단 뒤". 각 6줄 이내.
- [ ] 커밋 `docs(orders): 의사 코드에 비상정지 정리 길`(코드 패키지 안 문서라 구현자가 커밋).

### Task 10: 전체 시험, CI · Gazebo · 시나리오, 손 확인, PR 본문 초안

완료 조건은 아래 체크 상자 모두. 못 한 것은 "미검증(이유 한 줄)"로 PR 본문에 적음.

- [ ] fleet_core 전체를 ROS 없이 **실행**(Global Constraints 명령, 실패 0). 수집 검사만으로는 실행 중 import를 잡지 못함(Important 5).
- [ ] service_bridge ROS 없는 수집 검사 오류 0.
- [ ] fleet_manager 시험 전체(ROS, 도메인 77).
- [ ] `python tools/ci/check_contract.py` 심각 0. 바뀐 py 파일 ruff.
- [ ] `cd ~/iponic_ws && colcon build --packages-select fleet_core fleet_manager`(symlink 없이). `tools/ci/run_ros_local.sh`로 ros 작업을 로컬에서 한 번(`docs/CI_안내.md`).
- [ ] (v0.4) `ci-ros` 라벨은 붙이지 않음(12-17 사용자). ROS 시험(`fleet_manager` · `fake_robots` 관련)은 PR 전에 로컬에서 돌려 통과 · 건너뜀 수를 PR 본문에 적음. GitHub CI는 changes · lint · pytest만 봄.
- [ ] Gazebo 따로(`ci-ros`가 보지 않음): `colcon test --packages-select fleet_gz_sim` 한 번 + 대역을 고른 gz 시나리오 하나(`feat/e-stop-node` 인자, Task 0에서 적은 이름). `test_launch_wiring.py` · `test_launch_dock_wait.py`는 구성 객체만 보므로(fleet이 멈춰도 통과) 그것만으로 완료로 치지 않음. 로봇 `estop_required`를 켠 실행에서 `wait_ready`가 보는 IDLE 전에 발행기가 떠 있는지는 다른 PR: `feat/e-stop-node`.
- [ ] S(RQ-F11): `tools/sim/run_scenarios.sh`(`pc.launch.py`를 부름)를 대역을 골라 돌려 기존 시나리오 전부 통과. 대역 없이 돌리면 규칙 2로 goal이 0이 되어 실패하는 것이 정상(결정 1). `feat/e-stop-node` 전이면 "S 미검증 — 대역 인자 없음".
- [ ] M(RQ-F11, 조건부 — 다른 세션이 DB · ROS를 쓰지 않을 때, 사용자에게 먼저 물음). 활성 배포 전이면 **격리된 시험 DB에서만**(결정 3). 가짜 Pode 3대 + 진짜 브리지 · central + 대역 또는 실제 estop 노드(하나만, 결정 1). 
  - 운반 중 [비상정지] → 세 대 goal 취소 · 새 goal 0 · `HELD(ESTOP)` → 정리 버튼 → [비상정지 해제] → PAUSE에서 goal 0 → [작업 시작] → 확인 대기 아닌 Pode부터.
  - 기록(Important 6): 누르기 전 1초 동안 각 Pode가 실제로 움직였음(`/fleet/robots` 위치 변화 0.01 m 넘음), 누른 시각(HTTP 받은 시각)부터 1초 안에 위치 변화 0.01 m 이하. `ros2 bag`으로 남김.
  - 이력 확인(Critical 4): 새 `HELD`와 `ARM_FAULT → ESTOP` 두 길을 각각 하나씩 만들어 `status_history`를 봄. 브리지 웹 PR 전이면 새 `HELD`는 `reason` NULL · `detail.reported_reason = ESTOP`, `ARM_FAULT → ESTOP`은 같은 상태 보고라 이력 줄이 생기지 않고 옛 사유가 남는 것이 예상(`service_bridge/core/reports.py:121-135` · `:197-209`). 둘 다 활성 배포를 막는 까닭으로 적음.
- [ ] PR 본문 초안(push · PR은 사용자 확인 뒤, merge commit, `ci-ros` 라벨 없음 · 로컬 ROS 시험 결과를 본문에):
  - **병합 · 배포 조건:** `feat/e-stop-node` 뒤에 병합. 활성 배포는 es04(정상 · `_test` DB)와 `feat/e-stop-bridge-web` 뒤, 그 전 정지 시험은 격리된 시험 DB만. 실제 망(도메인 6)에는 estop 노드보다 먼저 배포하지 않음. 아래 순서 표.
  - **Critical 시험 단언(리뷰 요청):** `test_goal_made_then_stop_sends_nothing` · `test_goal_made_then_stop_in_one_batch`의 전송 0, `test_sent_then_stop_then_late_accept_cancels`의 취소 한 번, `test_arrival_then_stop_and_stop_then_arrival`의 보류 한 번 · 새 배정 0, `test_late_normal_swap_after_release_does_not_ship` · `test_release_then_run_late_swap_not_shipped`의 출고 0, `test_arm_lost_after_release_is_estop_not_arm_fault`, `test_switch_reset_waits_for_estop_decision`의 리셋 순서, `test_estop_forgets_outbound_leg_and_dock`의 확인 대기 Pode goal 0, `test_estop_cancels_three_moving_robots`의 `TROUBLE` 0, (v0.4) `test_isolated_late_fill_replaces_moved_progress`의 대체 수량 · `test_cleaner_lost_during_estop_not_counted`의 셈 0 · `test_switch_reset_waits_for_estop_decision` 두 순서, Dock 넷과 한계 시험, `test_lost_fill_by_real_timeout`의 보고 두 번 · 출고 0, `test_release_pause_run_dispatches_unchecked_first`, `test_switch_completes_during_estop` · `test_switch_waits_for_other_gates_during_estop`, `test_estop_gate_survives_switch`, `test_board_counting_rules`, `test_reinstate_refused_with_estop_hold`의 양성 대조, `test_no_estop_value_no_goal`.
  - **박정욱 님께 알릴 것(설계 12-2와 이번 판에서 새로 정한 판정):**
    - ① F-42 문구 두 줄(완료 판정에서만 `GATE_ESTOP` 뺌 · 전환 리셋이 막음을 풀지 않고 출발 판 PAUSE 관측만 버림).
    - ② R2-09 한 줄(`has_revived_hold`가 `ESTOP` 보류와 판단 전 Pode도 셈).
    - ③ 정지 중 fleet `/fleet/set_lock` 처리(이 PR은 바꾸지 않음, 열린 질문 Q2).
    - ④ 거절 순서(대상 → `ESTOP` → `NOT_TEST_MODE`, `resume_arm`은 대상(`NOT_FOUND`) → `ESTOP` → 앞 요청 `NOT_READY`, `force_input` `CLEAR`도 `ESTOP`).
    - ⑤ 정지 처리 때 아직 내보내지 않은 goal을 버림(매니저 `_drop_unsent_goals`), 노드 `_dispatch`도 막음 중 goal을 보내지 않음(로봇 goal은 `on_goal_not_sent`로 돌려 `GOAL_NOT_SENT` WARN 한 줄이 남음, P12).
    - ⑥ (v0.5, 회신 1) 정지 때 goal만 거두고 단계 · 목적지 · 길 · 점유 · 호출은 둠. 풂 뒤 확인 대기가 아닌 Pode는 남은 길을 이어 감(`_resume_route`, 통신 끊김 복구와 같음), 확인 대기 Pode는 제자리에서 기다린 뒤 받은 길 끝 노드 → 대기 자리(`_head_for` 한 줄, P10 · P17). 보류 검사는 `_held(m)` 하나(P18).
    - ⑦ `ESTOP` 결과 셈 제외 위치: 입구(`on_move_result` · `on_retreat_result` 첫 줄, `on_goal_rejected` 첫 줄, `on_dock_result` 첫 줄, v0.3 청소 로봇 갈래보다 먼저, v0.4 `on_goal_lost` 첫 줄)와 실패 처리(`_move_failed` · `_dock_failed` · `_settle_lost` 머리). 규칙 6은 "정지 때 goal을 지워 늦은 Dock 실패를 버림"(P3)으로 했고, Dock 실패가 정지 근거(fleet `true` · 로봇 상태 `ESTOP`)보다 모두 먼저 오면 셈(한계).
    - ⑧ 모드 전환 리셋이 정지 판단(팔 답 대기)과 아직 내보내지 않은 주문 보고를 기다림(`switch_waits`, `_start_mode_switch` · `_step_mode_switch`의 대기열 조건).
    - ⑨ 해제 뒤 세는 주문판: 주문 코어가 받아들였고 `board_usable`인 판, 해제 뒤 첫 판은 버림, STOP도 PAUSE처럼 셈(P9).
    - ⑩ 정지에 걸린 Pode의 관리자 조작: [치움]은 `ESTOP` 보류로, 판단 전 운반 건 명령(`force_partial` · `abort_trip`) 거절, [수동 출고 완료] 거절.
    - ⑪ 해제 때 확인 대기 대상에 판단 전 Pode를 넣음.
    - ⑫ 값 모름(estop 노드 · 대역 없음) 동안 goal 0(규칙 2, 결정 1의 병합 조건).
    - ⑬ (v0.4 P13) 늦은 담기 결과는 결과를 잃을 때 옮긴 진행 수를 대체(지금 C-02 격리 길의 더하기도 바꿈, 주문 코어 파일).
    - ⑭ (v0.4 P14) 전환 리셋 판정을 받은 편지함 한 묶음 뒤로(`_start_mode_switch` · `_step_mode_switch`).
    - ⑯ (v0.5, Q3 결정) 이어진 로봇이 `ESTOP`을 보고하면 `base_until`을 지움 → 정지 중 [치움]을 받음. 끊긴 채면 거절.
    - ⑮ (v0.4 P15, 한계) 해제 뒤 늦은 옛 판 여러 장: 새 장치 없음. 전제는 central 한 발행자 · 신뢰 QoS 차례 전달과 #86의 정지 중 [작업 시작] 거절. #86 없이 켜면 이 전제가 깨짐.

## 설계 절 → Task 대응

| 설계 | 내용 | Task |
|---|---|---|
| 5-1 1 ~ 5 | `GATE_ESTOP` · `set_estop` 기록 · `on_estop` · 떨어진 `HELD(ESTOP)` · 건드리지 않는 것 | 1 · 2 · 5 · 7 |
| 5-1 2번(기다림) | 팔 답만 기다리고 잃은 결과는 기다리지 않음(결정 2), 늦은 결과는 수량만 | 2 · 5 |
| 5-2 | `hold_buttons` · 화면 표 · 사례 파일 | 다른 PR: `feat/e-stop-bridge-web` |
| 5-2 | `ESTOP` 보류는 확정 `placed`만(`recovery.py:170`) | 3 |
| 5-2 | 0개 줄 [강제 출고 처리] | 3(fleet은 거절, Q6 결정 12-17). 화면에서 숨김은 다른 PR: `feat/e-stop-bridge-web` |
| 5-2 | [중단]은 출구가 아님(코드 그대로, `:731` · `:732` 고정) | 3(시험만) |
| 5-3 | R2-09 [다시 투입] 거절 | 3 · 5 |
| 5-3 | [작업 시작] 409 · 화면 버튼 | 다른 PR: `feat/e-stop-bridge-web` |
| 7장 ES-09 | 새 goal 막기 · goal 거두기 · 내보내지 않은 goal 버림 · 이동 단계는 두고 풂 뒤 이어 감(v0.5, 설계의 "경로 버림"과 다름, P10) · 쥔 팔 goal 버림 · `ESTOP` 결과 셈 제외 | 1 · 4 · 5 · 7 |
| 7장 규칙 1 ~ 7 | 막음 · 풂, 세는 주문판 | 6 · 7(규칙 6은 4) |
| 7장 F-42 문구 ① ② | R2-04 · R2-10 | 7 |
| 7장 거절 순서 | 대상 → `ESTOP` → `NOT_TEST_MODE` | 8 |
| 7장 정지 중 `set_lock` | 협의 | 열린 질문 Q2 |
| 7장 해제 뒤 다시 투입 판정 | 지금 위치 + 보류 로봇(판단 전 포함), 없음 · 오래됨은 확인 대기 | 5 · 6 · 7 |
| 7장 F-36 ① | 결정 1 묶음 | 끝 메모(넣지 않음) |
| 7장 ES-06 · ES-07 · ES-08 · ES-10, 대역 선택 인자 · `estop_required` 전달 | 로봇 · 가짜 팔 · 실행 파일 | 다른 PR: `feat/e-stop-node` · 담당 |
| 8-1 | 마감 되살림 | 다른 PR: `feat/e-stop-bridge-web` |
| 8-2 | 완료 판정에서만 `GATE_ESTOP` 제외, 전환 리셋은 정지 판단 뒤 | 7 |
| 8-2 | 복제 정리 한 줄 · 전환 순간 답 기록 | 다른 PR: `feat/e-stop-bridge-web` |
| 10장 주문 코어 줄 | | 2 · 3 |
| 10장 fleet 줄(RQ-F11 U · S · M, 거절 순서) | | 4 · 5 · 6 · 7 · 8 · 10 |
| 10장 v0.2: `test_switch_completes_during_estop` · `test_dock_failure_after_release_not_counted` · `test_on_estop_arm_result_lost` · `test_estop_gate_survives_switch` · `test_reinstate_refused_with_estop_hold` | | 7 · 4 · 2 · 7 · 3 |
| 10장 나머지 줄(DB · 브리지 · estop 노드 · 가짜 팔 · 화면) | | 다른 PR |
| 12-2 ① ~ ④ | 박정욱 님 알림 | 10(PR 본문, ⑤ ~ ⑫ 더함) |

RQ-F11 시험 표 U 줄은 8개이고(설계 10장의 "U 다섯 줄"은 v4 표보다 적게 적힘), ⑤ F-36 ①은 결정 1 묶음이라 빼고 7줄을 옮김: ① Task 4, ② Task 5, ③ Task 2 · 5, ④ Task 8, ⑥ Task 6, ⑦ Task 7, ⑧ Task 5. `StandBox`는 contract에 있지만 fleet 클라이언트가 없어 해당 없음(Task 5 docstring).

## 다른 PR과의 순서

코드 병합과 활성 배포(실제 망 · 정상 DB에서 fleet을 이 판으로 띄움)를 나눔(결정 3). (v0.5, 박정욱 님 회신 4) 박정욱 님 작업보다 이 PR이 먼저 들어가도 됨 — 그분 다음 동기화 때 `dev`를 받아 `cleaning.py` · `base.py` · `progress.py` 충돌을 그분이 풂.

| 차례 | PR · 일 | 코드 병합 | 활성 배포 | 생기는 일 · 대처 |
|---|---|---|---|---|
| 1 | `feat/e-stop-node`(estop 노드 · 대역 · 대역 선택 인자 · `estop_required` 전달) | 이 PR보다 먼저(결정 1) | estop 노드 하나만 띄움(대역과 함께 띄우지 않음) | 이 PR이 먼저 들어가면 대역 없는 모든 실행(`fakes.launch.py` · `gz.launch.py` · `run_scenarios.sh` · 실물)에서 값 모름이 계속 → fleet 새 goal 0(규칙 2). 그래서 병합 조건으로 둠 |
| 2 | 이 PR `feat/e-stop-core-fleet` | 1 뒤 | 3 · 4가 다 된 뒤 | 그 전의 정지 시험은 격리된 시험 DB에서만 |
| 3 | es04 마이그레이션(`design/db/migrate/2026-12-16-es04-estop.sql`, 정상 · `_test` DB 둘) | 다른 PR: `feat/e-stop-bridge-web` | 브리지보다 먼저 적용(DB → 브리지 → fleet, 설계 4-5) | 새 브리지가 마이그레이션 전에 `ESTOP`을 받으면 `ck_status_history_reason` CHECK → `DB_ERROR` → fleet 보고 대기열이 다시 보냄(사라지지 않음) |
| 4 | `feat/e-stop-bridge-web`(정지 때 PAUSE 기록 · [작업 시작] 409 · `TRIP_REASONS`에 `ESTOP`) | 2와 병렬 | 3 뒤 | — |
| (금지) | 구형 브리지 + 이 판 fleet을 활성으로 씀 | — | 하지 않음 | ① 새 `HELD`는 이력 `reason` NULL · `detail.reported_reason=ESTOP`(`reports.py:197-209`). ② 기존 `HELD(ARM_FAULT)`를 `ESTOP`으로 바꾸는 보고는 같은 상태 갈래에서 `reason is None`이면 이력 줄을 건너뛰어 옛 사유가 남음(`reports.py:121-135`). 둘 다 뒤 마이그레이션으로 되살아나지 않음. ③ 구형 브리지는 정지 때 PAUSE를 쓰지 않고 RUN을 거절하지 않음 → RUN이 남은 채 해제 뒤 fleet을 다시 켜면 규칙 1에 따라 첫 `false`로 열림 |

## 계획 판단

- **P1** 쉬던 Pode(주문 · stage · outbound · 팔 대기 없음)는 `on_estop`에서 정지에 걸리지 않고 바구니를 `NONE`으로 바꾸지 않음. 설계 5-1 3번의 꼬리 정리는 묶인 주문이 있던 Pode 기준이라 좁혀 읽음. 쉬던 Pode의 바구니까지 모름으로 두면 해제 뒤 전부 확인 대기가 되어 D-06(8회차 후보)을 앞당기게 됨.
- **P2 (결정 12-17)** `_judge_estop`은 팔 답(`asked`)만 기다리고 잃은 결과(`_lost`)는 기다리지 않음. 잃음이 확정되면(`ArmLost`) 바로 `HELD(ESTOP)`. 늦게 온 결과는 수량만 기록(`_DetachedHold` + 같은 상태 `HELD` 다시 보고, P11)하고 자동 출고하지 않음. 정지에 걸린 교환의 늦은 보통 결과도 같음. 설계 5-1 2번은 수정 단계에서 "팔 답만 기다림"으로 맞춤(검토 단계에는 기록만).
- **P3** 규칙 6의 "정지에 걸린 Dock 목표 표시"를 따로 두지 않음. `set_estop_hold(stop=True)`가 모든 goal을 지우므로 늦은 결과는 `_active`가 버림(시간 창 없음). 정지 근거가 하나도 없을 때 온 실패는 셈(한계, 시험으로 고정).
- **P4** `fault_resolved`도 `ESTOP` 거절에 넣음(설계 5-3 "[복구] · [장애 처리 완료] 로봇도 `ESTOP`으로 거절"을 fleet에서도 먼저 봄). 로봇이 이미 거절하므로 빼도 됨.
- **P5** 정지 때 통신이 끊긴 로봇의 goal도 취소 명령을 냄(모드 STOP은 끊긴 로봇만 취소하는 규칙이지만, 정지는 원칙상 모든 goal을 거둠). 끊긴 로봇에는 명령이 닿지 않아도 fleet 쪽 goal · 경로는 지워짐.
- **P6** 정지에 걸린 교환의 결과는 사유(`ESTOP` 또는 보통)와 `took_full`과 상관없이 출고하지 않고 `HELD(ESTOP)`로 둠(RQ-F11 U ② "자동 출고 0", 결정 2로 보통 결과까지 넓힘). 출고는 [강제 출고 처리]로 사람이 함.
- **P7** `EStopBlock`을 노드 밖 순수 모듈로(ModeSwitch와 같은 꼴). 노드 시험(ROS)보다 빠르게 규칙 1 ~ 7을 고정.
- **P8** 기존 노드 시험의 `EStop(false)`는 시험 세계가 토픽으로 냄(구독 길을 지나게).
- **P9** 해제 뒤 첫 주문판은 세지 않음. central은 1초마다 판을 다시 내므로(`central_node.py:236-245`) 둘째 판부터는 해제 뒤에 낸 것으로 봄. 판의 `stamp`와 정지 `stamp`를 견주지 않는 까닭: Gazebo 실행은 sim time(`gz.launch.py:288`)이고 estop 노드는 벽시계라 견줄 수 없음. 해제 직후 1 ~ 2초 안에 [작업 시작]을 누르면 풀리지 않을 수 있고, 그때는 규칙 7과 같이 [서비스 정지] → [작업 시작](안전한 쪽).
- **P10 (v0.5 고침, 12-17 박정욱 님 회신 1, 사용자 "추천안대로")** 정지 때 goal만 거두고 단계 · 목적지 · 길 · 점유 · 호출은 둠(통신 끊김과 같은 꼴). v0.4의 "이동 · 도킹 단계를 `IDLE`로 지움"은 버림: `_way`(goals :70)는 노드 위나 `SHARED` 구역에서만 길을 짜므로, 길을 버리면 급행 차선 한가운데 · 원호 위에 선 Pode가 해제 뒤 길을 못 짬. 풂 뒤 확인 대기가 아닌 Pode는 남은 길을 이어 가고, 확인 대기 Pode는 제자리에서 판단을 기다림. `AT_STATION` · `PARKED`는 그대로(작업대 · 출고대에 선 Pode가 팔 · 사람 곁을 떠나지 않음, calls :158-159).
- **P17 (v0.5)** 제자리에서 기다리는 범위를 회신의 "스테이션 작업 중이었거나 주문 코어가 보류 · 취소한 Pode"보다 넓혀 **해제 때 바구니 확인 대기(F-18, `release_checks`)가 된 Pode 전부**로 함. 그 집합은 보류 · 판단 전 Pode를 포함하고(설계 7장 해제 뒤 다시 투입 판정, 1차 U-06), 확인 대기 Pode가 옛 목적지로 움직이는 것이 Critical 3이었기 때문. 확인 대기는 [다시 투입]으로만 풀리므로 새 장치가 없음. 판단 뒤에는 받은 길 끝 노드까지 간 뒤 대기 자리로(기존 `_head_for`의 `stale` 꼴). **F-18 대상 판정(`release_checks`, 지금 위치 + 관련 보류)은 바꾸지 않고 그대로 읽음 — 운반 Pode 전부를 확인 대기로 두는 D-06(8회차 후보)이 아님.** 이 범위는 협의 문서 3판(`reports/스프린트_7회차/협의_fleet_비상정지연결_2026-12-17_사람용.md` 0-1장 ㉮)에서 박정욱 님께 확인.
- **P18 (v0.5, 회신 2)** 보류 검사는 `_held(m)` 하나. 이 PR은 `mode_wait` · `manual_hold` 자리를 모두 그것으로 바꿈(같은 PR에서 바꾸면 박정욱 님 다음 동기화 충돌도 이 한 곳으로 모임).
- **P11** 늦은 담기 결과의 수량은 `HELD(ESTOP)` 다시 보고로 DB에 반영(브리지는 같은 상태 보고면 수량만 고치고 사유가 같아 이력 줄을 쓰지 않음, `reports.py:115-135`). 그래야 화면 버튼(담은 수 0 · 1 이상)이 맞음. 버튼 보고를 기다리는 중이면 고치지 않고 WARN만.
- **P12** 노드 `_dispatch` 막음에서 로봇 goal은 `on_goal_not_sent`로 돌려줌. `GOAL_NOT_SENT` WARN 문구("action server is not ready")가 맞지 않지만, 코어가 막음 중 goal을 낸 것은 버그라 드러나는 편이 나음. 새 사건 코드는 만들지 않음.

- **P13 (v0.4, 사용자 12-17 "세 가지 모두 진행")** 늦은 담기 결과는 결과를 잃을 때 옮긴 진행 수를 대체함(Codex 문서 검토 1). `FillBasket`의 진행 · 결과 수는 같은 목표의 누적이라, 옮긴 진행 수에 결과를 더하면 같은 상품을 두 번 셈. 지금 `dev`의 C-02 격리 길(`_on_late`)이 이미 더하고 있어 그 길도 함께 고침(주문 코어는 사용자 파일). 진행 수보다 작은 결과가 오면 결과(팔이 확정한 수)를 따름.
- **P14 (v0.4)** 전환 리셋 판정을 받은 편지함 한 묶음 뒤로 옮김(Codex 문서 검토 4). 지금 노드는 받은 차례대로 처리해 `SystemMode` 콜백에서 바로 리셋할 수 있어, 같은 묶음의 `EStop(true)`가 정지 판단 전에 리셋을 놓칠 수 있음.
- **P15 (v0.4)** 해제 뒤 늦은 옛 판 여러 장(Codex 문서 검토 5): 새 장치를 두지 않음. 판은 central 하나가 같은 토픽에 내고 신뢰 QoS라 낸 차례대로 오므로, 해제 뒤 늦게 오는 판은 해제 전에 낸 판뿐. 정지 중에는 브리지가 PAUSE를 쓰고 [작업 시작]을 거절하므로(#86 ES-04, 설계 4-2) 그 판들에 "PAUSE 뒤 RUN"이 생길 수 없음. 풂에 필요한 RUN은 해제 뒤 사람이 누른 것만 남음. **전제:** #86이 같이 켜져 있음(활성 배포 조건, 결정 3). 한계로 PR 본문에 적음.
- **P16 (v0.4)** 청소 로봇의 결과 잃음도 셈 제외(Codex 문서 검토 6). `on_goal_lost` 첫 줄, Task 4의 다른 입구와 같은 판정.

## 열린 질문

| # | 상황 | 제안 |
|---|---|---|
| Q1 | 대역 선택 인자 · `estop_required` 전달을 어느 PR에 넣는지 | **결정(12-17)**: `feat/e-stop-node`에 넣고 이 PR은 그 뒤 병합, 시험 실행은 대역을 고름(결정 1). 실제 로봇 노드가 그 값을 받는지는 시험 5 진입 조건(그 PR 몫) |
| Q2 | 정지 중 fleet `/fleet/set_lock`(개발 도구 길) 처리는 박정욱 님과 협의할 일(설계 7장 · 12-2 ③) | 이 PR은 그대로 두고(로봇이 움직임이 따르면 `ESTOP`으로 거절, `SetLock.srv:4`) PR 본문에서 묻기. 답이 "fleet도 거절"이면 Task 8 꼴로 한 줄 |
| Q3 | `test_remove_during_estop_not_refused`(가)가 설계 12장 D-03 · 5-1의 가정(정지 중 [치움]이 `NOT_STOPPED`가 아님)을 `base_until`이 남은 조건에서 확인. 지금 코드(`health.py:83-87`)는 남은 시간만 보므로 거절될 수 있고, 고칠 곳은 교통 층(박정욱 님 파일) | **결정(12-17 박정욱 님 회신)**: (가) 이어져서 `ESTOP`을 보고했으면 받음 — `ROBOT_ESTOP` 보고 때 `base_until`을 지우는 한 줄(Task 4). (나) 끊긴 채면 거절 |
| Q4 | P2: 잃은 결과를 기다리지 않음(설계 5-1 2번과 다름) | **결정(12-17)**: 받아들임(결정 2). 늦은 결과는 수량만, 보통 교환 결과도 자동 출고 금지 |
| Q5 | 브리지 웹 PR보다 이 PR이 먼저 들어가면 그 사이 정지한 건의 이력이 어긋남 | **결정(12-17)**: 코드 병합과 활성 배포를 나눔. 활성 배포는 es04(정상 · `_test`)와 `feat/e-stop-bridge-web` 뒤, 그 전 정지 시험은 격리된 시험 DB만(결정 3) |
| Q6 | 설계 5-2 표는 담은 수 0인 `ESTOP` 보류에 [강제 출고 처리]를 보이지만, 확정 `placed`만 세면 fleet은 `ORDER_STATE`("담은 것이 없음", `recovery.py:177-178`)로 거절함(codex Important 6) | **결정(12-17, 사용자 "제안대로")**: fleet은 거절로 둠(기준 코드 그대로, Task 3 (라)). 화면에서 `ESTOP` 0개 줄은 [접수됨으로 되돌림]만 보임 — 다른 PR `feat/e-stop-bridge-web` Task 9 사례 파일, 설계 5-2 표는 그 PR Task 12에서 고침 |

## 결정 1 묶음 메모 (이 PR 본문에 넣지 않음)

결정 1 묶음을 넣기로 하면 이 PR(또는 그 뒤 커밋)에 F-36 ①을 더함: 로봇 `lock` 보고를 따라 `_released`를 맞춤 — `_observe_lock`(`fleet_manager_node.py:940-946`), `robot_calls.py:192-205`, `_lock_facts` :921, `_set_released` :866-897. 락 결과 확인(IR-62)과 재부팅 판정도 바뀌므로 순서가 뒤바뀌는 시험을 더하고 박정욱 님 리뷰 첫 항목으로. 매니저 `_reinstate_problem`의 `LOCK_RELEASED`(:386)와 함께 봄. 락 길 · `LOCK_RELEASED` 해제 거절 · 시험 6은 브리지 · estop 노드 쪽.

## Self-Review

- 설계 10장 v0.2 시험 다섯 이름을 그대로 씀: Task 2 · 3 · 4 · 7.
- codex Critical 1 ~ 3은 고칠 함수(매니저 `set_estop` · `_drop_unsent_goals`, 노드 `_dispatch` · `_release_arm_goals`, 주문 코어 `estop_caught` · `_estop_report` · `_on_late`, 노드 `_switch_can_reset`, 매니저 `switch_waits`, 교통 층 `estop_stopped` · `_held` · `_head_for` 한 줄(v0.5, v0.4의 `_estop_forget_leg`를 바꿈), 매니저 `hold_robots`)와 순서를 재현하는 시험을 Task 2 · 4 · 5 · 7에 적음. Critical 4는 순서 표 · Global Constraints · Task 10 M.
- Review Focus 일곱 줄마다 시험 Task를 적음.
- contract 1.10을 바꾸지 않음. 새 인터페이스 없음(구독 하나는 1.10에 있는 토픽). 새 사건 코드 없음.
- `adapters.py` · 브리지 · DB · 화면 · 가짜 팔 · F-36 ① · 대역 선택 인자는 Task에 없음.
- 줄 번호는 `cbc8583`에서 확인했고 `98aba33`과 같음. v0.3: `results.py` · `progress.py` · `cleaning.py` · `watch.py` · `drive.py`는 `6220897`에서 다시 확인. 설계의 `orchestrator.py:725`는 실제 :717.
- 설계와 다르게 고른 것은 P2(결정 2로 확정)와 Q6(12-17 결정, 설계 5-2 표는 `feat/e-stop-bridge-web` Task 12에서 고침). P1 · P3 · P9는 설계 문장을 좁혀 읽거나 기준을 정한 것이라 PR 본문에 적음. v0.5 P10 · P17은 설계 7장 ES-09의 "Pode goal 거두고 경로 버림"과 다름(박정욱 님 회신 1, 사용자 승인) — 설계 문장은 수정 단계에서 맞춤.

## 계획 판 기록

| 판 | 날짜 | 내용 |
|---|---|---|
| v0.1 | 2026-12-17 | 처음 씀(설계 v0.2, `cbc8583` 기준) |
| v0.2 | 2026-12-17 | codex 계획 검토 반영, 사용자 결정 1 ~ 6. 머리 · Global: 기준 `98aba33`, worktree `roscamp-work`, `feat/e-stop-node` 뒤 병합(결정 1), 코드 병합 · 활성 배포 나눔(결정 3), ROS 없는 fleet_core 실행. Task 0: worktree 확인 · `origin/dev`에서 전환, 대역 인자 이름 기록. Task 2: 전역 막음 `on_estop_block`과 `estop_caught`(해제로 안 지움) 나눔, 늦은 결과 수량만 · 보통 교환도 출고 금지(결정 2, P6 · P11), 정지 중 [치움] · 운반 건 명령 · [수동 출고 완료] 판정, 시작 상태 단언. Task 3: 판단 전 Pode도 [다시 투입] 거절, 버튼마다 새 보류, 0개 `force_ship` 거절(Q6), [중단] 두 갈래, 양성 대조. Task 4: 정지 때 이동 · 도킹 단계 `IDLE`(점유 유지), 결과 제외 위치(입구 셋 + 실패 처리 셋), Dock 넷 + 한계, `base_until` [치움] 시험. Task 5: `_drop_unsent_goals`, 값 모름에 팔 길도 막음, `switch_waits`, 판단 전 Pode를 `hold_robots`에, 실제 시간 초과 · Hello 복구 시험. Task 6: `on_board` 첫 판 버림 · STOP도 셈, 같은 값 재수신 구분. Task 7: `_dispatch` 전송 입구 막음, 주문판 세는 기준, 전환 리셋은 정지 판단 뒤, 경합 순서 시험. Task 8: `CLEAR` · `resume_arm` 순서(대상 → `ESTOP` → `NOT_READY`) · 새 요청 번호 · 같은 번호 재전송. Task 10: `ci-ros` 결과 · Gazebo 따로 · S를 완료 조건, M은 격리 DB · 움직임 기록 · 이력 두 길, 박정욱 님 알림 ⑤ ~ ⑫. 순서 표 · 열린 질문(Q1 · Q4 · Q5 결정, Q6 새) · 계획 판단(P9 ~ P12 새). Minor 2(줄 번호 · 재생 도구 경로)는 Task 3 · 5에 반영. 결정 4 · 5 · 6은 이 계획에 걸리는 곳이 없어 바꾸지 않음 |
| v0.2 (12-17 보탬) | 2026-12-17 | Q6 결정(사용자 "제안대로"): fleet은 담은 수 0 `ESTOP` 보류의 `force_ship`을 거절, 화면 숨김은 `feat/e-stop-bridge-web`. 판 그대로 |
| v0.2 (12-17 보탬 2) | 2026-12-17 | Task 0에 `pode_fsm.launch.py`의 `estop_required` 선언 줄(`feat/e-stop-node` Task 6 검토에서 나옴) |
| v0.3 | 2026-12-17 밤 | 구현 전 설계 검토(`참고사항/스프린트_7회차/검토_TT-120_ES-09_fleet_비상정지_2026-12-17.md`) 반영, 사용자 "추천안대로". 기준 `6220897`. Task 0 ~ 7 먼저(12-18 시험 5번), Task 8 · 9 · 10 일부는 시험 뒤. 12-18 시험판은 시험용 브랜치에 합쳐 시험 DB에서만. Task 0: `pode_fsm.launch.py` 줄은 #79로 끝남. Task 4: 청소 로봇 갈래보다 먼저 제외 판단(집 칸 Dock · 바로 서기 · routed), 시험 매개변수 셋 · 청소 goal 길 더함 |
| v0.4 | 2026-12-17 밤 | 검토자 3명 · Codex의 문서 · 계획 검토 반영, 사용자 "세 가지 모두 진행". Task 2: 늦은 담기 결과는 옮긴 진행 수를 대체(P13, C-02 격리 길 포함), 교환 `ESTOP` 뒤 `ArmFailedCmd` 0 시험. Task 4: `on_goal_lost` 청소 로봇 갈래 셈 제외(P16). Task 7: 전환 리셋은 받은 편지함 묶음 뒤 판정(P14), 늦은 판 여러 장 시험(P15). 머리 · Task 10: `ci-ros` 라벨은 붙이지 않음, 로컬 ROS 시험 결과를 PR 본문에 |
| v0.5 | 2026-12-17 밤 | 박정욱 님 회신 반영, 사용자 "추천안대로 v0.5로". Task 4: 정지 때 goal만 거두고 단계 · 목적지 · 길 · 점유 · 호출은 둠(`estop_stopped`), 풂 뒤 `_resume_route`로 이어 감, 확인 대기 Pode는 제자리 → 판단 뒤 받은 길 끝 노드 → 대기 자리(`_head_for` 한 줄, `_plannable`), 보류 검사 `_held(m)` 하나, 막음 동안 `tick_pick` 건너뜀, `ESTOP` 보고 때 `base_until` 지움(Q3 결정), 시험 넷 새로(이어 가기 · 길 못 짜는 자리 셋 · 60초 경보 0 · `_held`). Task 5: 길 못 짜는 자리에서 주문을 마치는 매니저 시험. P10 고침 · P17 · P18 새로, Review Focus 3 고침 · 8 새로, PR 본문 ⑥ 고침 · ⑯ 새로, 순서 표 위에 병합 순서 회신 |
