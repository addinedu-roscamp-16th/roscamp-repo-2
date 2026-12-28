# 비상정지 가짜 팔(ES-08) 구현 계획 (v0.2)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 가짜 양팔(`fake_workcell_node.py`)과 가짜 출고 팔(`fake_arm_node.py`)이 요청 문서 2-2(v4) 규칙 1 · 2 · 3 · 5 · 6을 지키게 한다(락 서버는 없음, F-43). 노드 파라미터 `estop_required`(처음 기본 false)로 켜고 끈다.

**Architecture:** 두 노드가 같이 쓰는 판단을 ROS 없는 작은 모듈 `estop_gate.py`(`EStopGate`)로 뗀다. 모름 · 정지 · 해제 · "같은 값 다시 받음 무시" · "처음 받은 값이 true면 기록을 잃음" · "정지 전이 횟수(`stop_count`)"를 여기서 정한다. 노드는 `/safety/estop`(LATCHED)을 구독해 이 판단을 따른다. 상태 보고에 `ESTOP`을 덮어 쓰고, 정지 중 새 목표는 수락한 뒤 사유 `ESTOP`으로 곧바로 끝내고, 수락된 목표는 **목표마다 정지를 기억**(등록 때 `stop_count`를 적어 두고 결과를 확정할 때 다시 비교)해 스스로 `ESTOP`으로 끝낸다. 단계 시작 · 완료 · 수량 반영은 정지 전이와 같은 락 안에서 "정지가 아닐 때만" 확정한다. 강제 입력 거절은 `FakeAdmin`에 비상정지 판단 함수를 하나 받아서 한다. `estop_required=false`이면 구독하지 않으므로 기존 동작과 시험이 그대로다.

**Tech Stack:** Python 3.12 · ROS 2 Jazzy(rclpy, 액션 · 서비스) · `fleet_interfaces` 1.10 · pytest(`sim/fake_robots/test`, ROS 시험은 `harness` 틀).

**Spec:** `docs/superpowers/specs/2026-12-15-sprint7-estop-design.md` v0.2 (7장 ES-08 줄 · 9장 "뒤" 줄 · 10장 "가짜 팔" 줄 · 결정 5). 규칙 원문은 `reports/스프린트_7회차/개발요청_fleet_7회차_2026-12-15_AI용.md` 2-2(v4)와 RQ-F10 표 "가짜 팔(F-43)" 칸.

**기준 커밋:** 줄 번호는 `98aba33`(시험 모드가 `dev`에 병합된 커밋. `cbc8583`과 코드 내용이 같아 줄 번호도 같음) 기준. 기준 코드는 `git -C /home/ane/dev_ws/roscamp-work show 98aba33:<경로>`로 읽는다. 구현은 `dev`에서 땀.

**v0.3 (12-17 밤, 사용자 "추천안대로" — TT-120과 함께 12-18 시험 5번용):** 기준 코드는 `origin/dev` `6220897`. #79 · #81로 `pode_fsm.admin.AdminState`에 비상정지 상태가 들어왔고 `FakeAdmin`은 그것을 물려받는다(`AdminState(robot_id, boot_id, estop_required, keys)`, `estop`(None=모름) · `estopped` · `set_estop(active)`(정지하면 강제 값 지움, 원래 `ERROR`는 `_error_kept`로 남김) · `_stopped_or_other`(대상 → `ESTOP` 순서) · `force` · `charge_end`가 이미 이 순서로 거절). 그래서 **Task 2는 새 `estop` 인자 · `ESTOP` 상수를 만들지 않고 이것을 쓴다**(Task 0 셋째 줄이 미리 적은 경우). 자세한 것은 Task 2 머리. 12-18 시험판은 이 브랜치(병합 전)를 시험용 브랜치에 TT-120 · #85 · #86과 합쳐 시험 DB에서만 쓴다.

**v0.4 (12-17 밤, 사용자 "세 가지 모두 진행" — Codex 문서 · 계획 검토 2):** 목표의 정지 횟수(`epoch`)를 `_execute` 입구가 아니라 **목표를 받을 때(`_on_goal`)** 적는다. 지금 두 노드는 수락(`_on_goal`)과 실행(`_execute`)이 따로라, 그 사이에 정지와 해제가 모두 지나가면 입구에서 읽은 값은 정지를 놓친다. 그래서 `_on_goal`이 그 요청 객체와 그때 `stop_count`를 적어 두고(`_unslotted`와 같은 `is` 구분), `_execute`는 그 값을 `epoch`로 써서 `snapshot() != (False, epoch)`이면 `ESTOP`으로 끝낸다. 적힌 값이 없으면(이론상 없음) 입구 값을 씀. Task 3 · 4 · 7에 반영, 시험 `test_accept_stop_release_then_execute_ends_estop`(두 노드).

**브랜치 이름:** `feat/e-stop-fake-arm` (계획 판단. 설계에 이름이 없음. 다른 비상정지 브랜치가 `feat/e-stop-*`이라 맞춤)

**담당:** 구현은 주문·운영 관제(사용자), 리뷰는 박정욱 님, `ci-ros` 라벨은 사용자가 붙임(에이전트는 붙이지 않음).

## Global Constraints

- 문서와 코드 주석은 한국어. 이 PR에는 화면 글이 없음.
- contract 1.10 그대로, 판을 올리지 않음. 인터페이스(msg · srv · action · contract · 명세 · 통신 규칙)를 바꾸지 않음. IR-72가 이미 "estop 노드가 없는 실행은 로봇의 비상정지 확인을 실행 인자로 끈다"를 적고 있어 문서 고침도 없음. 바꿔야 할 일이 생기면 사용자 확인 필요.
- 지킬 규칙은 1 · 2 · 3 · 5 · 6뿐. 규칙 4(락)는 가짜 팔에 락 서버가 없어 하지 않음(F-43). 규칙 7(통신 끊김)은 팔 담당 몫(P-07). `/{arm}/set_lock` 서버를 만들지 않음.
- 거절 순서는 대상 확인(`UNKNOWN_TARGET`) → `ESTOP` → `MODE_MISMATCH` · `NOT_TEST_MODE`(contract `request_rejected` 주석 · IR-72).
- 사유 `ESTOP`: 액션 결과는 생성된 상수 `FillBasket.Result.REASON_ESTOP` · `SwapBasket.Result.REASON_ESTOP`, 서비스 거절은 문자열 `"ESTOP"`(contract 사유 코드). 팔 상태는 `ArmState.STATE_ESTOP`.
- 서비스 응답은 공통 네 칸(`request_id` · `accepted` · `reason` · `detail`)을 모두 채운다. 같은 `request_id`는 처음 답을 그대로 돌려줌(IR-20).
- 1초 기준은 누른 시각부터 팔이 실제로 멈출 때까지(규칙 2). 가짜 팔 정지는 `cancel_seconds` 지연을 거치지 않음(7장 ES-08 줄). 시험은 **모의 동작이 멈춘 시각**(진행값이 더 안 변함)과 **첫 `ESTOP` 보고 시각**을 따로 잼(설계 9장 · 한계 8).
- 액션 최종 상태 조합(기존 `finish_action`): 성공이 아니고 취소가 수락돼 있으면 ROS 상태 `CANCELED`, 아니면 `ABORTED`. 어느 쪽이든 `Result.reason`은 `ESTOP`. 시험이 둘 다 확인.
- `estop_required` 기본값은 첫 병합에서 false. **`estop_required` 전달 경로(`pc.launch.py` → `fakes.launch.py` → 로봇 노드 파라미터, ES-10)와 대역(`estop_stub`)을 고르는 인자는 `feat/e-stop-node` 몫**(결정 1). 이 PR은 파라미터 이름 `estop_required`와 기본값 false만 맞춤. 켜질 때 노드는 값을 로그에 남김(규칙 8).
- 새 장치 · 경우별 설계를 더하지 않음(YAGNI). 설계가 비워 둔 곳은 기존 코드의 원칙을 따르고 "(계획 판단)"으로 표시.
- 빌드는 `cd ~/iponic_ws && colcon build --packages-select fake_robots`, `--symlink-install` 쓰지 않음. `~/iponic_ws/src/roscamp-repo-2`는 `/home/ane/dev_ws/roscamp-work`를 가리킴(그 worktree 하나에서 `dev` 기준으로 브랜치를 만들어 전환).
- ROS 시험 환경: `ROS_DOMAIN_ID`(예: 로컬 77, CI 42. 6은 운영 중이라 쓰지 않음)와 `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST`, `ROS_DISCOVERY_SERVER` 해제. `rclpy_session` 틀이 이 조건이 아니면 시험을 **조용히 건너뜀**. 시험 파일 안에 도메인 번호를 박지 않음(CI 도메인 42에서도 돌아야 함).
- 시험 명령(한 파일): `source /opt/ros/jazzy/setup.bash && source ~/iponic_ws/install/setup.bash && source ~/venv/iponic/bin/activate && export ROS_DOMAIN_ID=${ROS_DOMAIN_ID:-77} ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST; unset ROS_DISCOVERY_SERVER; PYTHONPATH=sim/fake_robots:$PYTHONPATH python -m pytest sim/fake_robots/test/<파일> -q -rs` (`PYTHONPATH=sim/fake_robots`는 설치본이 아니라 소스를 읽게 함. `-rs`로 건너뜀 사유를 봄. 마지막 Task에서 설치본으로 한 번 더)
- ruff: `uvx "ruff==0.17.6" check <바뀐 py 파일>` 새 지적 0.
- 커밋: 파일 경로를 적어 `git add`(`-A` · `commit -a` 금지), Task마다 따로. 끝 줄 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. 이 PR의 코드 · 시험 경로는 `docs/*` · `interfaces/*`가 아니라 훅 검토 대상이 아님. 계획 · 설계 파일을 만지는 Task 0만 "커밋은 컨트롤러가 함".
- `dev` 병합은 PR merge commit. push · PR 만들기는 사용자 확인 뒤에.
- CI 알려진 실패(`test_an_arm_error_shows_only_after_the_result_went_out`, `docs/CI_안내.md`)는 이 PR과 관계없음. CI는 `colcon test-result --verbose`로 판정하므로 발생하면 실패로 집계됨. 결과에 "기존 알려진 실패"로만 적음.

## 이 PR의 범위와 회귀 확인

변경 파일은 아래 "파일 구조" 표의 7개가 전부다. 두 노드만이 아니라 **공유 `fake_admin.py`와 새 게이트 모듈**도 이 PR 범위이고, 이 둘은 `estop_required=false`에서도 코드가 실행되므로 아래 기존 시험을 **회귀 확인 항목**으로 돌린다(Task 2 · 4 · 7 · 9에서 각각, 기대: 기존대로 PASS, 알려진 실패 1건 외 새 실패 0).

| 기존 시험 | 지키는 동작 |
|---|---|
| `test_ros_workcell.py::test_slow_cancel_keeps_the_server_busy_until_its_result` | 취소 지연(`cancel_seconds`) 동안 서버가 바쁨. 정지 아닐 때 그대로 |
| `test_ros_workcell.py::test_a_second_goal_is_rejected_while_busy` | 정지 아닐 때 바쁘면 새 목표 거절(`REJECT`) |
| `test_ros_force.py::test_a_forced_arm_error_cancels_the_fill_holding_and_stays_until_resolved` | 강제 `ERROR`: 쥔 채 멈춤, 결과 `CANCELED`, `fault_resolved`까지 남음 |
| `test_ros_force.py::test_fault_resolved_is_refused_while_the_forced_error_key_is_still_set` | 강제 `ERROR` 키가 남으면 `NOT_READY` |
| `test_ros_force.py::test_swap_fail_*` · `test_ros_arm.py` 전체 | 출고 팔 정상 교환 · 강제 실패 |
| `test_fake_admin.py` 전체 | `force` · `set_mode` · `fault_resolved`의 기존 판단 순서 |

## Review Focus

1. 값을 아직 모르는 동안(`estop_required=true`, 첫 값 오기 전) 담기 · 교환 목표가 시작되지 않고, 모드를 아직 못 받은 팔도 `MODE_MISMATCH`가 아니라 `ESTOP`으로 끝남. (Task 3 `test_workcell_unknown_value_*`, Task 7 `test_ship_arm_unknown_value_*`)
2. 관제가 정지와 함께 목표를 취소해도(`cancel_seconds`가 큰 시나리오, **이미 취소 대기에 들어간 뒤 정지가 와도**) 결과가 1초 안에 `ESTOP`으로 나가고, ROS 최종 상태는 취소 수락 여부대로 `CANCELED` 또는 `ABORTED`. (Task 4)
3. 정지 수신과 단계 시작 · 완료 · 수량 반영의 순서가 정해져 있음: 정지를 받은 뒤에는 재고 차감 · 담기 확정 · 교환 단계 완료가 일어나지 않고, 짧은 정지 · 해제 사이클도 놓치지 않음. (Task 4 `*_commit_*`, Task 7)
4. 집어 든 채 멈춘 상품이 사라지거나 두 번 세어지지 않음: 선반 + 담음 + 쥔 것(`uncertain`)이 처음 재고와 같고, 쥔 팔은 정지 중 `holding` · 그리퍼 닫힘을 유지. 출고 팔도 단계별 쥔 값을 정해 `uncertain`에 해당하는 `took_full` · `put_empty_done` · `holding` 조합을 확인. (Task 4, Task 7)
5. 해제만으로 스스로 움직이거나 새 목표를 이어 하지 않음. **팔마다** 작업 참여 · 쥠 · 원래 고장 · 기록 잃음을 따져 `ERROR`와 `IDLE`을 가름(한 팔만 담던 중이면 반대 팔은 `IDLE`). 출고 팔의 해제 뒤 `ERROR`는 스스로 풀리지 않고 새 교환도 막음. (Task 6, Task 8)
6. 같은 `active` 값을 같은 `stamp`로 다시 받아도 아무것도 바뀌지 않고, 정지 중 지운 강제 값이 해제 뒤 되살아나지 않으며, 정지 중 거절한 요청을 해제 뒤 같은 `request_id`로 다시 보내도 처음 답(`ESTOP`)이 나감. (Task 1, Task 5, Task 6, Task 8)

---

## 파일 구조

| 파일 | 일 |
|---|---|
| `sim/fake_robots/fake_robots/estop_gate.py` (새) | ROS 없는 판단: 필요 여부 · 모름 · 정지 · 해제 · 같은 값 무시 · 기록 잃음 · 정지 횟수 |
| `sim/fake_robots/fake_robots/fake_admin.py` (공유) | `FakeAdmin`이 비상정지 판단 함수를 받아 `force` · `fault_resolved`를 `ESTOP`으로 거절 |
| `sim/fake_robots/fake_robots/fake_workcell_node.py` | 가짜 양팔: 구독 · 덮어쓴 상태 · 거절 · 중단 · 쥔 것 · 강제 값 지움 · 해제 |
| `sim/fake_robots/fake_robots/fake_arm_node.py` | 가짜 출고 팔: 같음(중단 · 쥔 것 대신 교환 도중 · 해제 뒤 정리 상태) |
| `sim/fake_robots/test/test_estop_gate.py` (새) | `EStopGate` 순수 시험 |
| `sim/fake_robots/test/test_fake_admin.py` | `ESTOP` 거절 더함 |
| `sim/fake_robots/test/test_ros_estop_arms.py` (새) | 두 노드의 ROS 시험(발행기 도우미 포함) |

`setup.py` · `package.xml` · `resource/` · launch는 바꾸지 않음(새 모듈은 `find_packages`가 잡고, `fleet_interfaces`는 이미 `exec_depend`). entry point도 그대로.

---

### Task 0 (컨트롤러): 브랜치와 문서

- [ ] `dev`에 contract 1.10(`EStop` 메시지, `ArmState.STATE_ESTOP`, 두 액션의 `Result.REASON_ESTOP`)이 있는지 확인(PR #73). 없으면 시작하지 않음(못 들어오면 시험 5에 "가짜 팔 미검증"). 병합 순서는 설계 9장 "뒤" 줄을 따르고, 결정 1에 따라 `feat/e-stop-core-fleet`은 `feat/e-stop-node` 뒤에 병합됨(이 PR은 둘과 파일이 겹치지 않음).
- [ ] `/home/ane/dev_ws/roscamp-work`에서 `git fetch origin && git switch -c feat/e-stop-fake-arm origin/dev`. 마감 보완 PR(`feat/sprint7-close-followup`)이 먼저 병합됐으면 그 위에서 땀. 빌드 링크 `~/iponic_ws/src/roscamp-repo-2`가 이 worktree를 가리키는지 `readlink -f`로 확인.
- [ ] 이 계획 파일을 브랜치에 옮김. spec-reviewer · decision-scout → 사용자 확인 → `--mark` → 커밋 `docs: 비상정지 가짜 팔(ES-08) 구현 계획 v0.2`. 설계 파일은 다른 계획이 옮기므로 이 PR에서는 옮기지 않음.
- [ ] 병합 뒤 줄 번호 다시 확인(아래 파일은 다른 사람이 만진 적이 있음):
  - `fake_admin.py` · `pode_fsm/admin.py`: 박정욱 님 RQ-F10(ES-06)이 `FakeAdmin.force` · `charge_end`에 `ESTOP` 거절을 넣었을 수 있음(`98aba33`의 `FakeAdmin.force`에는 없음). 이미 `ESTOP` 상수나 비상정지 인자(`AdminState`의 플래그 등)가 있으면 Task 2는 그것을 쓰게 맞추고 이 계획의 `estop` 인자 · 상수를 새로 만들지 않음. 어느 쪽이든 `ESTOP`이 대상 확인 다음 · 모드 확인 앞이라는 순서는 같음.
  - `fake_pode_node.py`에 `estop_required`가 이미 있으면 파라미터 이름 · 로그 문구를 그것과 맞춤.
  - `test_ros_*`에 `EStop` 발행 도우미가 이미 있으면 Task 3의 `EStopPub`을 새로 쓰지 않고 가져옴.
- [ ] `fleet_interfaces`를 1.10으로 다시 빌드(`EStop` · `REASON_ESTOP`이 필요): `cd ~/iponic_ws && colcon build --packages-select fleet_interfaces`. 확인: `python -c "from fleet_interfaces.msg import EStop, ArmState; from fleet_interfaces.action import FillBasket, SwapBasket; print(ArmState.STATE_ESTOP, FillBasket.Result.REASON_ESTOP, SwapBasket.Result.REASON_ESTOP)"` → `ESTOP ESTOP ESTOP`.
- [ ] 기준선 기록: 아래 "회귀 확인" 표의 기존 시험을 **고치기 전에** 한 번 돌려 건수 · 건너뜀 · 기존 실패를 적어 둠(Task 9에서 비교).
- [ ] 명세 판 · contract 판은 올리지 않음(인터페이스 변경 없음).

### Task 1: `EStopGate` (ROS 없는 판단, 규칙 1 · 3 · 6의 "같은 값" 줄)

**Files:**
- Create: `sim/fake_robots/fake_robots/estop_gate.py`
- Test: `sim/fake_robots/test/test_estop_gate.py` (새)

**Interfaces:**
- Produces: 두 노드와 `FakeAdmin`이 쓰는 판단.
  - 상수 `STOP = "STOP"`, `RELEASE = "RELEASE"`, `SAME = "SAME"` (`receive`가 돌려주는 사건 이름).
  - `class EStopGate(required: bool)`
    - `required: bool` (읽기)
    - `stopped -> bool`: `required`가 false면 늘 False. true면 값이 `None`(모름)이거나 `active=true`일 때 True.
    - `lost_record -> bool`: 첫 값이 `true`로 시작해 정지 순간의 기록을 모르는 채 정지 중이면 True. 해제하면 False로 되돌아감.
    - `stop_count -> int`: `STOP` 사건이 난 횟수(처음 값 `true`도 셈). 목표가 등록 때 이 값을 적어 두고 결과를 확정할 때 비교해, 그 사이 정지 · 해제 사이클을 놓치지 않게 함.
    - `snapshot() -> tuple[bool, int]`: `(stopped, stop_count)`를 한 번에 읽음(두 값이 같은 순간의 것).
    - `receive(active: bool) -> str`: 값을 받아 `STOP` · `RELEASE` · `SAME` 중 하나. `required`가 false면 늘 `SAME`. 같은 값 다시 받음은 `SAME`(상태를 안 바꿈). 첫 값이 `false`면 `RELEASE`(모름 → 해제, 되돌릴 기록 없음), 첫 값이 `true`면 `STOP`이고 `lost_record`가 켜짐.
  - 안에서 `threading.Lock` 하나로 `receive` · 읽기를 지킴(구독 콜백 · 서비스 · 액션 스레드가 함께 읽음).

- [ ] **Step 1: 실패하는 시험** `test_estop_gate.py`

```python
from fake_robots.estop_gate import RELEASE, SAME, STOP, EStopGate


def test_a_gate_that_is_not_required_never_stops():
    g = EStopGate(False)
    assert g.stopped is False
    assert g.receive(True) == SAME and g.stopped is False
    assert g.snapshot() == (False, 0)


def test_a_required_gate_stops_until_the_first_false():
    g = EStopGate(True)
    assert g.stopped is True, "값을 모르면 정지와 같다(규칙 1)"
    assert g.receive(False) == RELEASE
    assert g.stopped is False and g.lost_record is False


def test_the_first_value_true_is_a_stop_that_lost_its_record():
    g = EStopGate(True)
    assert g.receive(True) == STOP
    assert g.stopped is True and g.lost_record is True
    assert g.receive(False) == RELEASE
    assert g.lost_record is False


def test_the_same_value_again_changes_nothing():
    g = EStopGate(True)
    g.receive(False)
    assert g.receive(False) == SAME
    assert g.receive(True) == STOP and g.lost_record is False, "켜진 뒤 본 정지는 기록을 안 잃음"
    assert g.receive(True) == SAME and g.stopped is True
    assert g.receive(False) == RELEASE
    assert g.receive(False) == SAME


def test_stop_count_counts_every_stop_even_a_short_one():
    g = EStopGate(True)
    g.receive(False)
    start = g.snapshot()
    assert start == (False, 0)
    g.receive(True)
    g.receive(True)  # 같은 값은 세지 않음
    g.receive(False)
    assert g.snapshot() == (False, 1), "해제된 뒤에도 정지가 있었다는 흔적이 남음"
    g.receive(True)
    assert g.snapshot() == (True, 2)
```

- [ ] **Step 2: 실패 확인** `PYTHONPATH=sim/fake_robots python -m pytest sim/fake_robots/test/test_estop_gate.py -q` → 모듈이 없어 FAIL(`ModuleNotFoundError`). 이 시험은 ROS가 필요 없음.
- [ ] **Step 3: 구현** `estop_gate.py`. 값은 `None`(모름) · `True` · `False` 셋 중 하나로 들고, 모름에서 받은 첫 값이 `true`일 때만 `lost_record`를 켠다. `STOP`을 낼 때마다 `stop_count`를 1 올린다.
- [ ] **Step 4: 통과 확인** 같은 명령 → 5건 PASS.
- [ ] **Step 5: 커밋** `git add sim/fake_robots/fake_robots/estop_gate.py sim/fake_robots/test/test_estop_gate.py` → `feat(fake_robots): 가짜 팔 비상정지 판단 EStopGate (ES-08)`

### Task 2: `FakeAdmin`이 강제 입력 · 장애 처리 완료를 `ESTOP`으로 거절 (규칙 3)

**v0.3 판단(Task 0 셋째 줄의 경우):** `dev` `6220897`의 `AdminState`가 이미 `estop_required` · `set_estop` · `estopped` · `_stopped_or_other`를 갖고, `force`(CLEAR 포함)는 대상 → `ESTOP` → 시험 모드 순서로 거절하며, 정지하면 강제 값을 지운다. 따라서:
- 아래 Interfaces의 `ESTOP` 상수 · `estop: Callable` 인자는 만들지 않는다. 노드는 `FakeAdmin(..., estop_required=<파라미터>)`로 만들고, `/safety/estop` 콜백에서 `EStopGate.receive`와 **같은 자리에서** `admin.set_estop(msg.active)`를 부른다(두 상태가 어긋나지 않게 한 함수에서). `estop_required=false`면 `AdminState.estop`이 처음부터 False라 지금 동작 그대로.
- `force` 시험은 새로 만들기보다 `FakeAdmin(..., estop_required=True)` + `set_estop`으로 아래 기대값(대상 먼저, CLEAR까지 거절, 같은 번호는 처음 답)이 이미 맞는지 고정하는 시험으로 둔다.
- 남는 구현은 `fault_resolved`뿐: `dev`의 `FakeAdmin`(또는 노드)에 있는 지금 `fault_resolved` 길을 찾아, `_stopped_or_other`로 대상 → `ESTOP`을 먼저 보고 → `check` → `clear` 순서, 모두 `_once` 안(IR-20). 이름 · 위치는 `dev` 코드에 맞춤.
- Task 5의 "정지하면 강제 값 지움"은 `AdminState.set_estop`이 이미 하므로 노드 쪽 중복 지움을 만들지 않는다.

**Files:**
- Modify: `sim/fake_robots/fake_robots/fake_admin.py:44-52`(생성자), `:64-`(`force`의 `judge`), `fault_resolved` (v0.3: 줄 번호는 `98aba33` 기준이라 낡음. 위 판단대로 `fault_resolved`만 고침)
- Test: `sim/fake_robots/test/test_fake_admin.py`

**Interfaces:**
- Consumes: Task 0에서 본 `dev`의 `ESTOP` 상수가 없을 때만 아래를 새로 만듦.
- Produces: `ESTOP = "ESTOP"`(모듈 상수), `FakeAdmin(..., estop: Callable[[], bool] | None = None)`.
  - `force`: 판단 순서 `UNKNOWN_TARGET` → `ESTOP` → 시험 모드 확인. `kind == CLEAR`도 거절. `set_mode`는 거절하지 않음.
  - `fault_resolved(request_id, robot_id, now, clear=None, check=None)`: 판단 순서 `UNKNOWN_TARGET` → `ESTOP` → `check() -> Reply | None`(None이 아니면 그 `Reply`로 거절, 양팔의 기존 `NOT_READY` 자리) → `clear()`. **전부 `_once` 안**이라 거절 답도 request_id 기억을 따름(같은 번호는 처음 답, IR-20). `estop`이 None이면 기존 동작 그대로(`check` · `ESTOP`만 건너뜀).

- [ ] **Step 1: 실패하는 시험** (`test_fake_admin.py`에 더함)

```python
def test_force_is_refused_with_estop_before_the_mode_check():
    stopped = {"on": True}
    a = FakeAdmin("arm_ship", "boot-1", keys=SHIP_ARM_KEYS, estop=lambda: stopped["on"])
    a.mode = "NORMAL"  # 비상정지 중이면 NOT_TEST_MODE보다 ESTOP이 먼저
    assert a.force("e1", "arm_ship", "CONDITION", "swap_fail", "TAKE_FULL", 0.0).reason == "ESTOP"
    assert a.force("e2", "arm_ship", "CLEAR", "", "", 0.0).reason == "ESTOP", "CLEAR까지 거절"
    assert a.force("e3", "arm_left", "CLEAR", "", "", 0.0).reason == "UNKNOWN_TARGET", "대상이 먼저"
    stopped["on"] = False
    assert a.force("e4", "arm_ship", "CLEAR", "", "", 0.0).reason == "NOT_TEST_MODE"
    assert a.force("e1", "arm_ship", "CONDITION", "swap_fail", "TAKE_FULL", 1.0).reason == "ESTOP", \
        "같은 request_id는 처음 답(IR-20)"


def test_set_mode_is_taken_during_estop():
    a = FakeAdmin("arm_ship", "boot-1", keys=SHIP_ARM_KEYS, estop=lambda: True)
    assert a.set_mode("m1", "TEST", 0.0).accepted and a.mode == "TEST"


def test_fault_resolved_checks_target_then_estop_then_the_arms_own_condition():
    stopped = {"on": True}
    ran = []
    a = FakeAdmin("arm_left", "boot-1", keys={}, estop=lambda: stopped["on"])
    not_ready = lambda: Reply(False, "NOT_READY", "forced ERROR; clear first")  # noqa: E731
    assert a.fault_resolved("r0", "arm_right", 0.0, clear=lambda: ran.append(0)).reason \
        == "UNKNOWN_TARGET", "대상이 먼저(정지 중이어도)"
    assert a.fault_resolved("r1", "arm_left", 0.0, clear=lambda: ran.append(1)).reason == "ESTOP"
    assert ran == [], "거절하면 복구를 실행하지 않음"
    stopped["on"] = False
    assert a.fault_resolved("r1", "arm_left", 1.0, clear=lambda: ran.append(2)).reason == "ESTOP", \
        "정지 중 거절한 번호를 해제 뒤 다시 보내도 처음 답이고 실행하지 않음"
    assert ran == []
    assert a.fault_resolved("r2", "arm_left", 2.0, clear=lambda: ran.append(3),
                            check=not_ready).reason == "NOT_READY"
    assert a.fault_resolved("r3", "arm_left", 3.0, clear=lambda: ran.append(4),
                            check=lambda: None).accepted and ran == [4]
```

(`Reply`는 `fake_admin`이 이미 가져오는 이름. 시험 파일 위쪽 import에 없으면 더함.)

- [ ] **Step 2: 실패 확인** `... pytest sim/fake_robots/test/test_fake_admin.py -q -k "estop or fault_resolved_checks"` → `TypeError: unexpected keyword 'estop'`로 FAIL.
- [ ] **Step 3: 구현** 생성자에 `estop` 인자를 받아 `self._estop`에 두고, `force`의 `judge`에서 대상 확인 바로 뒤에 검사. `fault_resolved`는 `judge` 안에서 `UNKNOWN_TARGET` → `ESTOP` → `check` → `clear` 순서. `keys is None`(옛 동작) 길은 건드리지 않음(가짜 팔은 항상 `keys`를 줌). `pode_fsm`이 쓰는 기존 `fault_resolved(request_id, robot_id, now, clear=None)` 호출은 그대로 통과해야 함.
- [ ] **Step 4: 통과 확인** 같은 명령 + 파일 전체(`-q`) → 기존 시험 포함 PASS. `test_ros_pode.py` · `test_ros_force.py` 중 `fault_resolved` · `force`를 쓰는 기존 시험도 한 번(회귀 확인 표).
- [ ] **Step 5: 커밋** `git add sim/fake_robots/fake_robots/fake_admin.py sim/fake_robots/test/test_fake_admin.py` → `feat(fake_robots): FakeAdmin 강제 입력 · 장애 처리 완료를 ESTOP으로 거절 (ES-08 규칙 3)`

### Task 3: 가짜 양팔 — 구독 · 값 모름 · `ESTOP` 상태 · 정지 중 새 목표 (규칙 1 · 3, 파라미터)

**Files:**
- Modify: `sim/fake_robots/fake_robots/fake_workcell_node.py` — 생성자(`:77-` 파라미터 · 구독 · `FakeAdmin(... estop=...)` `:111`), `_on_goal`(`:300`), `_publish_states`(`:230`), `_mode_mismatch`(`:312`)와 `_execute` 첫머리(`:325`)
- Test: `sim/fake_robots/test/test_ros_estop_arms.py` (새)

**Interfaces:**
- Consumes: `EStopGate`(Task 1), `FakeAdmin(estop=)`(Task 2).
- Produces:
  - 노드 파라미터 `estop_required: bool`, 기본 `False`. 켜질 때 `estop_required=<값>`을 info 로그로 남김(규칙 8).
  - `self._gate: EStopGate`. 값이 true인 파라미터일 때만 `contract.name("estop")`을 `to_ros_qos(contract.qos("estop"))`(LATCHED)로 구독, 콜백 `_on_estop(msg: EStop) -> None`. false면 구독하지 않음.
  - 상태 보고: `self._gate.stopped`이면 두 팔의 `ArmState.state`가 `ArmState.STATE_ESTOP`(`detail` 빈 값). 나머지 칸(`lock` · `mode` · `holding` · `forced`)은 그대로.
  - **정지 중 새 목표**: ROS 목표 접수 응답에는 사유가 없으므로(rclpy `GoalResponse`는 수락 · 거절뿐), 정지 중에는 `_on_goal`이 **수락**하고 바로 `ESTOP` 결과로 끝낸다. 이때 작업 슬롯(`_busy`)과 열린 목표(`_run`)를 **건드리지 않는다**(이미 도는 목표가 있어도 그 목표의 슬롯을 지우지 않음). 구분: `_on_goal`이 정지 중 받은 요청 객체를 `self._unslotted`에 적어 두고, `_execute` 입구에서 `handle.request`가 그 객체인지(`is`)로 슬롯 소유를 가림(rclpy는 `goal_callback`에 준 요청 객체를 그대로 `handle.request`로 둠, `rclpy/action/server.py:328`. Step 2에서 확인). 정지가 아닐 때는 기존 그대로(바쁘면 `REJECT`).
  - `_mode_mismatch(handle)`를 `_reject(handle, reason)`으로 바꿔 두 사유가 같은 길을 씀(결과 `placed=[]`, `missing`은 요청 전부). 슬롯을 잡은 목표만 `_busy`를 풀고, `_unslotted` 목표는 풀지 않음. (v0.4) `_on_goal`이 받을 때 `self._gate.stop_count`를 그 요청 객체와 함께 `self._accept_epoch`(요청 객체 `is` 비교로 찾는 작은 목록, 꺼내면 지움)에 적음. `_execute`는 맨 앞에서 `stopped, now = self._gate.snapshot()`과 적힌 `epoch`(없으면 `now`)를 견주어 `stopped`이거나 `now != epoch`면 `_reject(handle, FillBasket.Result.REASON_ESTOP)`, 그다음 `mode_gate`면 `MODE_MISMATCH`(순서: `ESTOP` → `MODE_MISMATCH`). `epoch`는 Task 4가 `_Run`에 넘김.
  - 시험 도우미(이 파일 위쪽):
    - `class EStopPub(harness)` — `send(active, source="ADMIN") -> float`가 `EStop`을 발행하고 보낸 `time.monotonic()`을 돌려줌. 발행기는 LATCHED QoS, 값이 바뀔 때마다 `stamp.sec`가 1씩 커짐. `resend(active) -> float`는 **같은 값을 같은 `stamp`로** 다시 발행(같은 값 재수신 시험용).
    - `mark(seen) -> dict` — 팔마다 지금까지 받은 상태 개수. `wait_state(seen, arms, state, timeout, since=None)` — `since`(위 `mark` 값)가 있으면 **그 뒤에 온 새 메시지**만 보고 모든 팔의 마지막 상태가 `state`가 될 때까지 기다림(이미 본 `IDLE`을 다시 읽는 것을 막음).
    - `reports_of(seen, arm, since)` — 그 뒤에 온 메시지 목록(`state` · `holding` · `gripper` · `forced` 비교용).

- [ ] **Step 1: 실패하는 시험** `test_ros_estop_arms.py` 앞부분

```python
"""가짜 양팔 · 가짜 출고 팔의 비상정지(ES-08, 규칙 1 · 2 · 3 · 5 · 6, 락 서버 없음 F-43)."""
import time

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")

from conftest import CONTRACT, wait_until, write_scenario  # noqa: E402
from fleet_core.common.contract import load_contract, to_ros_qos  # noqa: E402
from fleet_interfaces.msg import ArmState, EStop  # noqa: E402
from builtin_interfaces.msg import Time  # noqa: E402
from test_ros_workcell import Cell, arm_states, counts, result_of, set_mode  # noqa: E402

C = load_contract(CONTRACT)
ARMS = ("arm_left", "arm_right")
REQUIRED = {"estop_required": True}


class EStopPub:
    def __init__(self, harness):
        import rclpy.node
        node = harness.add(rclpy.node.Node("estop_stub"))
        self.pub = node.create_publisher(EStop, C.name("estop"), to_ros_qos(C.qos("estop")))
        self.sec = 100

    def send(self, active, source="ADMIN"):
        self.sec += 1  # 값이 바뀔 때마다 stamp가 커진다(EStop.msg)
        return self._publish(active, source)

    def resend(self, active, source="ADMIN"):
        return self._publish(active, source)  # 같은 값 · 같은 stamp

    def _publish(self, active, source):
        self.pub.publish(EStop(active=active, source=source, stamp=Time(sec=self.sec)))
        return time.monotonic()


def last(seen, arm):
    return seen[arm][-1] if seen.get(arm) else ArmState()


def mark(seen):
    return {arm: len(msgs) for arm, msgs in seen.items()}


def reports_of(seen, arm, since):
    return seen[arm][since.get(arm, 0):]


def wait_state(seen, arms, state, timeout=1.0, since=None):
    since = since or {}
    return wait_until(lambda: all(
        reports_of(seen, a, since) and reports_of(seen, a, since)[-1].state == state
        for a in arms), timeout)


def test_workcell_unknown_value_reports_estop_and_ends_a_fill_with_estop(harness, tmp_path):
    cell = Cell(harness, tmp_path, node_params=REQUIRED, mode=None)  # 모드도 아직 모름
    seen = arm_states(cell)
    assert wait_state(seen, ARMS, "ESTOP", 5.0), "값을 모르면 정지와 같다(규칙 1)"
    handle, _ = cell.send(A=2, C=1)
    assert handle.accepted, "정지 중 새 목표는 수락한 뒤 ESTOP 결과로 끝낸다"
    result = result_of(handle)
    assert result.success is False and result.reason == "ESTOP", "MODE_MISMATCH보다 먼저"
    assert result.placed == [] and counts(result.missing) == {"A": 2, "C": 1}
    assert cell.shelf("arm_left") == {"A": 3, "B": 1}, "아무것도 집지 않음"
    assert set_mode(cell.probe, "arm_left", "NORMAL", "m1").accepted, "모드 알림은 받음(규칙 3)"


def test_workcell_first_false_goes_estop_then_idle_and_the_next_fill_works(harness, tmp_path):
    estop = EStopPub(harness)
    cell = Cell(harness, tmp_path, node_params=REQUIRED)
    seen = arm_states(cell)
    assert wait_state(seen, ARMS, "ESTOP", 5.0), "첫 값 전에는 ESTOP"
    since = mark(seen)
    estop.send(False)
    assert wait_state(seen, ARMS, "IDLE", 5.0, since), "첫 false 뒤 새 메시지가 IDLE"
    states = [m.state for m in seen["arm_left"]]
    assert "ESTOP" in states and states.index("ESTOP") < len(states) - 1 - states[::-1].index("IDLE"), \
        "ESTOP → IDLE 전이를 봄"
    result, _ = cell.fill(A=1)
    assert result.success is True and counts(result.placed) == {"A": 1}


def test_workcell_new_goal_during_a_stop_ends_with_estop_without_touching_the_busy_slot(
        harness, tmp_path):
    estop = EStopPub(harness)
    estop.send(False)
    cell = Cell(harness, tmp_path, node_params=REQUIRED,
                arm={"seconds_per_item": 1.0, "swap_seconds": 0.4, "fail_rate": 0.0})
    seen = arm_states(cell)
    assert wait_state(seen, ARMS, "IDLE", 5.0)
    first, _ = cell.send(A=3)
    assert first.accepted
    estop.send(True)
    second, _ = cell.send(A=1)  # 첫 목표가 아직 정리 중일 수 있는 틈
    assert second.accepted, "바쁜 서버도 정지 중에는 수락 뒤 ESTOP으로 끝냄(REJECT 아님)"
    assert result_of(second).reason == "ESTOP"
    assert result_of(first).reason == "ESTOP", "둘째가 첫째의 슬롯을 지우지 않음"
    estop.send(False)
    # 슬롯이 새지 않았다: 정리(ERROR)가 끝난 뒤에는 새 목표를 받는다(Task 6이 ERROR 해제 절차를 다룸)
    assert cell.node._busy is False


def test_workcell_estop_not_required_ignores_the_signal(harness, tmp_path):
    estop = EStopPub(harness)
    cell = Cell(harness, tmp_path)  # 기본 estop_required=false
    seen = arm_states(cell)
    assert wait_state(seen, ARMS, "IDLE", 5.0)
    estop.send(True)
    time.sleep(0.5)
    assert last(seen, "arm_left").state != "ESTOP"
    assert cell.node.get_parameter("estop_required").value is False
    assert cell.fill(A=1)[0].success is True
```

- (v0.4) 같은 파일에 `test_accept_stop_release_then_execute_ends_estop`(가짜 양팔): 실행기 시간에 기대지 않고 노드 메서드를 차례로 부름 — `_on_goal(req)`(수락) → `_on_estop(EStop(active=True))` → `_on_estop(EStop(active=False))` → `_execute(handle)`(`handle.request is req`) → 결과 `reason == ESTOP`, 담은 수 0, `_busy` 풀림. 대조: 수락 뒤 정지 없이 실행하면 보통대로 담음.
- [ ] **Step 2: 실패 확인** `... pytest sim/fake_robots/test/test_ros_estop_arms.py -q -rs` → 첫 시험은 `estop_required`를 모르는 파라미터로 넘겨 노드가 값을 무시해 `ESTOP`을 못 봄(FAIL), 둘째는 `ESTOP`이 안 나와 `wait_state` 시간 초과, 셋째는 둘째 목표가 `REJECT`되어 FAIL, 넷째는 `get_parameter` 선언 없음으로 FAIL. 건너뜀이 0건인지도 확인(`-rs` 출력). 같은 단계에서 rclpy가 `goal_callback`에 준 요청 객체를 `handle.request`로 그대로 두는지 한 번 확인(`/opt/ros/jazzy/lib/python3.12/site-packages/rclpy/action/server.py:328`). 다르면 `_unslotted`를 목표 안의 `order_id` 같은 값이 아니라 `handle.goal_id`를 쓰는 `handle_accepted_callback`로 바꾸고 계획 판단에 적음.
- [ ] **Step 3: 구현** (서명과 위 Interfaces대로)
  - 구독 · 상태 타이머는 기본 콜백 그룹. 콜백은 짧게. 액션 실행과 양팔 일꾼은 별도 스레드라서 **순서는 구독 콜백의 순서에 기대지 않고** `EStopGate.snapshot()`과 `_state_lock`으로 정한다(Task 4).
  - `_on_estop`은 `self._gate.receive(msg.active)`가 `STOP` · `RELEASE`면 `_begin_estop()` · `_end_estop()`을 부르고(이 Task에서는 빈 틀, Task 4 · 6에서 채움), 끝에서 `_publish_states()`를 한 번 바로 불러 5 Hz 주기를 기다리지 않음(1초 기준).
  - `FakeAdmin(arm, ..., estop=lambda: self._gate.stopped)`로 둘 다 넘김. `self._gate`는 `FakeAdmin`을 만들기 전에 만들어 둠.
- [ ] **Step 4: 통과 확인** 같은 명령 → 4건 PASS(건너뜀 0). 기존 `test_ros_workcell.py`도 한 번: `... pytest sim/fake_robots/test/test_ros_workcell.py -q` → 기존대로(회귀 확인 표. 알려진 실패 1건 외 PASS). 특히 `test_a_second_goal_is_rejected_while_busy`.
- [ ] **Step 5: 커밋** `git add sim/fake_robots/fake_robots/fake_workcell_node.py sim/fake_robots/test/test_ros_estop_arms.py` → `feat(fake_robots): 가짜 양팔 비상정지 구독 · 값 모름 정지 · 정지 중 새 목표 ESTOP (ES-08 규칙 1 · 3)`

### Task 4: 가짜 양팔 — 열린 목표를 1초 안에 `ESTOP`으로 끝냄 · 쥔 것 유지 · 단계 확정 순서 (규칙 2)

**Files:**
- Modify: `sim/fake_robots/fake_robots/fake_workcell_node.py` — `_Run`(`:62-`), `_begin_estop`(새), `_execute`(`:325-`, 등록 `:334-338`, 취소 대기 `:347-349`, 결과 확정 `:350-353` · 사유 정하는 곳 `:359-`, 최종 상태 `:375-378`), `_go_on`(`:387`), `_work`(`:391-444`의 `halt` 검사 `:414` · `:424` · `:429`와 재고 차감 `:407` · 담기 확정 `:434`), `_hold`(`:446`)
- Test: `sim/fake_robots/test/test_ros_estop_arms.py`

**Interfaces:**
- Consumes: `_on_estop` → `_begin_estop()`(Task 3 빈 틀), `EStopGate.snapshot()` · `stop_count`.
- Produces:
  - `_Run(handle, epoch)`: `epoch`는 Task 3에서 목표를 받을 때 적은 `stop_count`(v0.4). `_Run.estop: threading.Event`(정지를 받음 · 깨우기용), `_Run.carry: dict[str, str]`(팔 → 지금 쥔 상품 종류. 집기를 확정할 때 채우고 담기를 확정하거나 선반에 돌려놓을 때 지움), `_Run.halted() -> bool`(= `halt` 또는 `estop`). `_go_on` · `_work`의 "강제 ERROR로 쥔 채 멈춘다" 갈래는 `run.halt.is_set()` 대신 `run.halted()`를 봄(담기 · 놓기 도중 상품은 쥔 것으로 남김, 바구니를 기다리다 멈춘 것도 쥔 채).
  - **등록**: `_execute`가 `self._run = run`을 두는 **같은 `_state_lock` 안에서** `self._gate.snapshot()`을 다시 읽어 `(stopped, stop_count) != (False, run.epoch)`이면 `run.estop.set()`(입구 검사와 등록 사이에 정지가 들어온 목표를 놓치지 않음). 이후 `_begin_estop`은 같은 락 안에서 `self._run`을 보고 `run.estop.set()`.
  - **확정 락(`_commit`)**: `_commit(run, fn) -> bool` = `_state_lock` 안에서 `run.halted()`이면 False(아무것도 안 함), 아니면 `fn()`을 하고 True. `_work`의 **재고 차감**(집기 확정, 동시에 `run.carry[arm]=kind`)과 **담기 확정**(`run.placed` · `_placed[arm]` 증가, `run.carry` 지움)을 이것으로 감쌈. `sleep_until`이 기한에 닿아 True를 돌려도 그 직후 `_commit`이 False면 "확정 못 함"으로 처리: 집기 전이면 상품은 선반에 그대로, 놓기 확정 전이면 쥔 것(`uncertain`)으로 남기고 `_hold`. (`sleep_until`은 기한 도달 시 마지막 정지 검사를 안 하기 때문. `common.py:107`)
  - `_begin_estop()`(`STOP` 사건마다 한 번): `_state_lock` 안에서 ① 열린 목표가 있으면 `run.estop.set()`, ② 지금 쥔 상품이 있는 팔(`run.carry`에 있음 · 상태 `PLACING`)은 `_holding[arm]=True`(5 Hz 상태 한 번에도 `holding`이 비지 않게). 해제 뒤 `ERROR` 판정(팔별)은 Task 6.
  - **결과 확정**: 취소 대기 `self._sc.sleep_until(self._cancel_at + cancel_seconds, ...)`의 `alive`를 `lambda: self._running() and not run.estop.is_set()`로 바꿔 정지로 끊을 수 있게 함. 강제 `ERROR`의 `time.sleep(ERROR_FIRST_S)`도 `run.estop.wait(ERROR_FIRST_S)`로 바꿔 정지로 끊음. 결과 사유를 정하기 **직전**에 `estopped = run.estop.is_set() or self._gate.stop_count != run.epoch`를 한 번 계산(`_run`을 비운 뒤의 틈에 들어온 정지 · 짧은 정지 · 해제 사이클도 이 목표의 정지로 셈. 목표별 정지 표시는 결과를 확정할 때까지 유지).
  - 결과 사유 우선순위: `ESTOP`(`FillBasket.Result.REASON_ESTOP`) > 강제 종료 > 팔 고장 > 취소. `estopped`이면 `success=False`. `placed_confirmed`는 지금처럼 `run.placed`와 같고 쥔 것은 `uncertain`. 최종 ROS 상태는 기존 `finish_action(handle, False)` 그대로(취소가 수락돼 있으면 `CANCELED`, 아니면 `ABORTED`).
  - 정지로 끝난 목표는 취소 지연(`cancel_seconds`)을 기다리지 않고, 강제 `ERROR`용 `ERROR_FIRST_S` 대기도 하지 않음(7장 ES-08 줄).

- [ ] **Step 1: 실패하는 시험**

```python
STOCK = {"arm_left": {"A": 9}, "arm_right": {"C": 9}}


def started_cell(harness, tmp_path, stock=STOCK, **arm):
    """estop 노드가 false를 낸 뒤 켜진 양팔과 그 상태 구독. (estop, cell, seen)"""
    estop = EStopPub(harness)
    estop.send(False)
    cfg = {"seconds_per_item": 0.4, "swap_seconds": 0.4, "fail_rate": 0.0, **arm}
    cell = Cell(harness, tmp_path, node_params=REQUIRED, stock=stock, arm=cfg)
    seen = arm_states(cell)
    assert wait_state(seen, ARMS, "IDLE", 5.0)
    return estop, cell, seen


def progress(cell):
    """모의 동작이 얼마나 나갔나: 선반 재고 · 담은 수. 정지하면 더 안 변해야 한다."""
    return (cell.shelf("arm_left"), cell.shelf("arm_right"), dict(cell.node._placed))


def test_workcell_without_a_stop_the_same_goal_keeps_going(harness, tmp_path):
    """정지 없는 대조 실행: 같은 시나리오가 끝까지 감(정지가 멈춘 것임을 보이는 기준)."""
    estop, cell, seen = started_cell(harness, tmp_path, seconds_per_item=0.6)
    handle, fb = cell.send(A=3, C=3)
    assert wait_until(lambda: fb, 10.0)
    before = progress(cell)
    result = result_of(handle)
    assert result.success is True and counts(result.placed) == {"A": 3, "C": 3}
    assert progress(cell) != before, "정지 없이는 진행값이 계속 변함"


def test_workcell_estop_skips_cancel_seconds_and_a_late_stop_wakes_the_cancel_wait(
        harness, tmp_path):
    estop, cell, seen = started_cell(harness, tmp_path, cancel_seconds=5.0)
    handle, fb = cell.send(A=5, C=5)
    assert handle.accepted and wait_until(lambda: fb, 10.0)
    res = handle.get_result_async()
    # 취소가 수락돼 일꾼이 멈추고 서버가 취소 대기(5초)에 들어간 뒤에 정지를 보낸다
    cancel = handle.cancel_goal_async()
    assert wait_until(cancel.done, 5.0)
    time.sleep(0.4)
    assert cell.node._cancel_at is not None and not res.done(), "취소 대기에 들어감"
    t0 = estop.send(True)
    assert wait_until(res.done, 1.0) and time.monotonic() - t0 < 1.0, "대기 도중 정지가 깨움"
    out = res.result()
    assert out.result.success is False and out.result.reason == "ESTOP"
    assert out.status == 5, "취소가 수락돼 있으면 ROS 상태는 CANCELED(5), 사유는 ESTOP"
    assert wait_state(seen, ARMS, "ESTOP", 1.0)


def test_workcell_estop_without_a_cancel_ends_aborted_with_estop(harness, tmp_path):
    estop, cell, seen = started_cell(harness, tmp_path, seconds_per_item=1.0)
    handle, fb = cell.send(A=5, C=5)
    assert handle.accepted and wait_until(lambda: fb, 10.0)
    res = handle.get_result_async()
    t0 = estop.send(True)
    assert wait_until(res.done, 1.0) and time.monotonic() - t0 < 1.0
    out = res.result()
    assert out.result.reason == "ESTOP" and out.status == 6, "취소 없이 정지: ABORTED(6)"


def test_workcell_estop_during_the_forced_error_wait_still_reports_estop(harness, tmp_path):
    estop, cell, seen = started_cell(harness, tmp_path, seconds_per_item=1.0)
    for arm in ARMS:
        assert set_mode(cell.probe, arm, "TEST", f"t-{arm}").accepted
    handle, fb = cell.send(A=5, C=5)
    assert handle.accepted and wait_until(lambda: fb, 10.0)
    from test_ros_estop_arms import force_call  # Task 5의 도우미(같은 파일이라 Task 5에서 위로 옮김)
    assert force_call(cell.probe, "arm_left", "STATE", "ERROR", "x", "fe1").accepted
    estop.send(True)  # 강제 ERROR가 결과를 늦추는 틈(ERROR_FIRST_S)
    assert result_of(handle).reason == "ESTOP", "그 틈에 들어온 정지도 결과에 반영"


def test_workcell_estop_conserves_every_item(harness, tmp_path):
    estop, cell, seen = started_cell(harness, tmp_path, seconds_per_item=1.0)
    handle, _ = cell.send(A=6, C=6)
    assert wait_until(lambda: "PLACING" in cell.node._state.values(), 10.0)
    estop.send(True)
    result = result_of(handle)
    assert result.reason == "ESTOP"
    assert counts(result.placed_confirmed) == counts(result.placed)
    for arm, kind in (("arm_left", "A"), ("arm_right", "C")):
        on_shelf = cell.shelf(arm).get(kind, 0)
        placed = counts(result.placed).get(kind, 0)
        held = counts(result.uncertain).get(kind, 0)
        assert on_shelf + placed + held == 9, "선반 + 담음 + 쥔 것 = 처음 재고(거짓 출고 0)"


def test_workcell_estop_keeps_exactly_what_it_holds_while_placing(harness, tmp_path):
    estop, cell, seen = started_cell(harness, tmp_path, seconds_per_item=1.0)
    handle, fb = cell.send(A=3)  # 왼팔만 씀
    assert wait_until(lambda: len(fb) >= 1, 10.0), "첫 상품 담음"
    assert wait_until(lambda: cell.node._state["arm_left"] == "PLACING", 5.0), "둘째를 놓는 중"
    estop.send(True)
    result = result_of(handle)
    assert result.reason == "ESTOP" and counts(result.placed) == {"A": 1}
    assert counts(result.uncertain) == {"A": 1}, "놓다가 멈춘 상품 하나가 정확히 쥔 것"
    assert cell.shelf("arm_left") == {"A": 7}, "9 - 담음 1 - 쥔 것 1"
    assert wait_state(seen, ("arm_left",), "ESTOP", 1.0)
    now = last(seen, "arm_left")
    assert now.holding and now.gripper == ArmState.GRIPPER_CLOSED
    time.sleep(1.0)
    assert last(seen, "arm_left").holding, "정지 중 풀리지 않음"
    assert not last(seen, "arm_right").holding, "쓰지 않은 팔은 쥔 것이 없음"


def test_workcell_estop_while_picking_leaves_the_item_on_the_shelf(harness, tmp_path):
    estop, cell, seen = started_cell(harness, tmp_path, seconds_per_item=2.0)
    handle, fb = cell.send(A=2)
    assert wait_until(lambda: cell.node._state["arm_left"] == "PICKING", 5.0)
    estop.send(True)
    result = result_of(handle)
    assert result.reason == "ESTOP" and result.placed == [] and result.uncertain == []
    assert cell.shelf("arm_left") == {"A": 9}, "집기를 확정하기 전이라 선반 그대로"
    assert wait_state(seen, ("arm_left",), "ESTOP", 1.0)
    assert not last(seen, "arm_left").holding


def test_workcell_commit_after_the_deadline_does_not_run_after_a_stop(harness, tmp_path):
    """sleep_until이 기한에 닿은 순간 정지가 들어오면 그 단계를 확정하지 않는다."""
    estop, cell, seen = started_cell(harness, tmp_path, seconds_per_item=0.4)
    handle, fb = cell.send(A=9)
    assert wait_until(lambda: fb, 10.0)
    estop.send(True)
    result = result_of(handle)
    snap = progress(cell)
    placed = counts(result.placed).get("A", 0)
    held = counts(result.uncertain).get("A", 0)
    assert cell.shelf("arm_left").get("A", 0) + placed + held == 9, "정지 뒤 확정이 합을 깨지 않음"
    time.sleep(1.0)
    assert progress(cell) == snap, "결과가 나간 뒤 재고 · 담은 수가 더 변하지 않음"


def test_workcell_halt_progress_stops_within_one_second_and_stays_stopped(harness, tmp_path):
    estop, cell, seen = started_cell(harness, tmp_path, seconds_per_item=0.5)
    handle, fb = cell.send(A=9, C=9)
    assert wait_until(lambda: fb, 10.0), "정지 전 진행이 있음"
    t0 = estop.send(True)
    result_of(handle)
    snap1 = progress(cell)
    stopped_at = time.monotonic()
    assert stopped_at - t0 < 1.0, "모의 동작이 1초 안에 멈춤(결과가 나간 시각)"
    first_estop_report = wait_until(
        lambda: all(last(seen, a).state == "ESTOP" for a in ARMS), 1.0)
    assert first_estop_report, "첫 ESTOP 보고도 따로 1초 안"
    time.sleep(5.0)
    assert progress(cell) == snap1, "5초 동안 더 진행하지 않음"
```

(`test_workcell_commit_after_the_deadline_*`는 타이밍 경합 시험이라 위 형태만으로는 기한에 닿는 순간을 보장하지 못한다. 구현 Step에서 결정적인 단위 시험을 하나 더함: 노드의 `_state_lock`을 시험이 잡아 둔 채 일꾼이 기한을 넘기게 하고, 그 사이 `_gate.receive(True)` · `_begin_estop()`을 부른 뒤 락을 풀면 재고와 `run.carry`가 바뀌지 않는지 본다. 이름은 `test_workcell_commit_is_refused_once_a_stop_was_taken`.)

- [ ] **Step 2: 실패 확인** `... pytest sim/fake_robots/test/test_ros_estop_arms.py -q -rs -k "cancel_seconds or aborted or forced_error_wait or conserves or exactly or picking or commit or halt_progress or keeps_going"` → 정지를 받아도 목표가 계속 돌거나 `CANCELED` · 5초 지연으로 FAIL(대조 시험 `keeps_going`은 구현 전에도 PASS해야 함).
- [ ] **Step 3: 구현** 위 Interfaces대로. 기존 `halt` 의미(강제 ERROR, 사유 `CANCELED`, `ERROR_FIRST_S` 대기)는 그대로 두고 `estop`만 앞에 끼움. `_commit` 안에서 `_change_stock`을 부르므로 락 순서는 `_state_lock` → `_stock_lock` 한 방향만(`_stock_lock`을 쥔 채 `_state_lock`을 잡는 곳이 없는지 `grep`).
- [ ] **Step 4: 통과 확인** 같은 명령 → PASS. 회귀: `test_ros_workcell.py` · `test_ros_force.py` 전체도 기존대로(특히 `test_slow_cancel_keeps_the_server_busy_until_its_result`, `test_a_forced_arm_error_cancels_the_fill_holding_and_stays_until_resolved`).
- [ ] **Step 5: 커밋** `git add sim/fake_robots/fake_robots/fake_workcell_node.py sim/fake_robots/test/test_ros_estop_arms.py` → `feat(fake_robots): 가짜 양팔 정지 시 열린 목표를 1초 안에 ESTOP으로 끝냄, 쥔 것 유지 · 단계 확정 순서 (ES-08 규칙 2)`

### Task 5: 가짜 양팔 — 강제 값 지움 · 정지 중 거절 · 장애 처리 완료 (규칙 3 나머지 · 5)

**Files:**
- Modify: `sim/fake_robots/fake_robots/fake_workcell_node.py` — `_begin_estop`, `_on_fault_resolved`(`:209`)
- Test: `sim/fake_robots/test/test_ros_estop_arms.py`

**Interfaces:**
- Consumes: Task 4 `_begin_estop`, Task 2 `FakeAdmin(estop=)` · `fault_resolved`.
- Produces:
  - `_begin_estop`이 `_admin_lock` 안에서 공유 강제 값 사전(`self._admin[arm].forced_values`는 두 팔이 같은 객체)을 `clear()`하고 **`logger.info`로 지운 키 목록을 한 줄 남김**(규칙 5의 사건 · 로그). `_forced_err`(강제 ERROR의 멈춘 모습)는 지우지 않음: 강제 값 지우기는 `CLEAR`와 같아 "지워도 `fault_resolved`까지 남는다"(`:182` 주석).
  - `_on_fault_resolved`는 기존 본문을 `self._admin[arm].fault_resolved(request.request_id, request.robot_id, time.monotonic(), clear=..., check=...)`로 통과시킴. `check`는 기존 `forced ERROR` 검사(`NOT_READY`, detail `forced ERROR; clear first`), `clear`는 기존 `_resolved_n` · `_error_until` · `_forced_err` · `_holding` · 상태 초기화. 그래서 판단 순서가 `UNKNOWN_TARGET → ESTOP → 기존 NOT_READY → 복구`이고 **처음 답을 기억**함. 응답은 네 칸(`request_id` · `accepted` · `reason` · `detail`) 모두 채움. 값을 아직 모르는 동안(`stopped`)도 `ESTOP`.
  - `force`는 Task 2의 `FakeAdmin` 거절을 그대로 씀.

- [ ] **Step 1: 실패하는 시험**

```python
def force_call(probe, arm, kind, key="", value="", request_id="f", robot_id=None):
    from fleet_interfaces.srv import ForceInput
    client = probe.create_client(ForceInput, C.name("robot_force", robot=arm))
    assert client.wait_for_service(10.0)
    fut = client.call_async(ForceInput.Request(request_id=request_id, robot_id=robot_id or arm,
                                               kind=kind, key=key, value=value))
    assert wait_until(fut.done, 5.0)
    return fut.result()


def resolve_call(probe, arm, request_id, robot_id=None):
    from fleet_interfaces.srv import RobotCommand
    client = probe.create_client(RobotCommand, C.name("arm_fault_resolved", arm=arm))
    assert client.wait_for_service(10.0)
    fut = client.call_async(RobotCommand.Request(request_id=request_id,
                                                 robot_id=robot_id or arm))
    assert wait_until(fut.done, 5.0)
    return fut.result()


def test_workcell_estop_clears_forced_values_for_good_and_logs_it(harness, tmp_path, caplog):
    estop, cell, seen = started_cell(harness, tmp_path)
    for arm in ARMS:
        assert set_mode(cell.probe, arm, "TEST", f"t-{arm}").accepted
    assert force_call(cell.probe, "arm_left", "STATE", "ERROR", "x", "f1").accepted
    assert wait_until(lambda: last(seen, "arm_left").forced == ["ERROR"], 5.0)
    estop.send(True)
    assert wait_until(lambda: last(seen, "arm_left").forced == [], 1.0)
    assert cell.node._admin["arm_left"].forced_values == {}
    estop.send(False)
    time.sleep(0.6)
    assert last(seen, "arm_left").forced == [], "해제 뒤에도 되살아나지 않음"
    # 규칙 5의 사건 기록: 노드 로그에 지운 키가 남는다(캡처 방식은 ROS 로거에 맞춰 Step 3에서 정함)


def test_workcell_estop_refuses_force_and_fault_resolved_but_takes_set_mode(harness, tmp_path):
    estop, cell, seen = started_cell(harness, tmp_path)
    for arm in ARMS:
        assert set_mode(cell.probe, arm, "TEST", f"t-{arm}").accepted
    estop.send(True)
    assert wait_state(seen, ARMS, "ESTOP", 1.0)
    assert force_call(cell.probe, "arm_left", "CLEAR", request_id="f2").reason == "ESTOP"
    assert force_call(cell.probe, "arm_left", "STATE", "ERROR", "x", "f3").reason == "ESTOP"
    res = resolve_call(cell.probe, "arm_left", "r1")
    assert res.accepted is False and res.reason == "ESTOP" and res.request_id == "r1"
    assert set_mode(cell.probe, "arm_left", "NORMAL", "m9").accepted


def test_workcell_unknown_value_also_refuses_commands(harness, tmp_path):
    """값 모름 = 정지: 첫 값이 오기 전에도 관리 명령을 ESTOP으로 거절하고 set_mode는 받는다."""
    EStopPub(harness)  # 값을 내지 않는 발행기
    cell = Cell(harness, tmp_path, node_params=REQUIRED)
    seen = arm_states(cell)
    assert wait_state(seen, ARMS, "ESTOP", 5.0)
    assert set_mode(cell.probe, "arm_left", "TEST", "t1").accepted
    assert force_call(cell.probe, "arm_left", "STATE", "ERROR", "x", "f1").reason == "ESTOP"
    assert resolve_call(cell.probe, "arm_left", "r1").reason == "ESTOP"


def test_workcell_fault_resolved_checks_the_target_first_and_remembers_the_first_answer(
        harness, tmp_path):
    estop, cell, seen = started_cell(harness, tmp_path)
    assert resolve_call(cell.probe, "arm_left", "r0", robot_id="arm_right").reason \
        == "UNKNOWN_TARGET", "정지가 아니어도 대상이 틀리면 UNKNOWN_TARGET"
    estop.send(True)
    assert wait_state(seen, ARMS, "ESTOP", 1.0)
    assert resolve_call(cell.probe, "arm_left", "r1", robot_id="arm_right").reason \
        == "UNKNOWN_TARGET", "정지 중에도 대상이 먼저(잘못된 robot_id가 ESTOP이 되지 않음)"
    first = resolve_call(cell.probe, "arm_left", "r2")
    assert first.reason == "ESTOP"
    estop.send(False)
    again = resolve_call(cell.probe, "arm_left", "r2")  # 해제 뒤 같은 번호 재전송
    assert again.accepted is False and again.reason == "ESTOP", "처음 답. 복구를 실행하지 않음"
    assert resolve_call(cell.probe, "arm_left", "r3").accepted, "새 번호는 기존 복구 조건대로"
```

(캡처는 `rclpy` 로거가 `caplog`에 안 잡히면 노드가 로그 대신 내부 목록 `self._estop_log: list[str]`에 같은 문장을 더하게 하고 시험이 그 목록을 읽는 방식으로 바꿈. 첫 시험 마지막 줄 주석을 그 단언으로 대체한다. 노드 쪽 대응 로그는 시나리오 모니터의 `FORCED` 기록 형식과 맞춘다: `scenario_monitor_node.py:130`.)

- [ ] **Step 2: 실패 확인** → 강제 값이 남거나 거절 사유가 `NOT_READY` 등으로 달라 FAIL, 잘못된 `robot_id`가 `ESTOP`으로 나옴.
- [ ] **Step 3: 구현** 위 Interfaces대로.
- [ ] **Step 4: 통과 확인** `-k "forced_values or refuses_force or unknown_value_also or fault_resolved_checks"` PASS, `test_ros_force.py` 전체 기존대로(`test_fault_resolved_is_refused_while_the_forced_error_key_is_still_set`가 `NOT_READY` · detail 그대로).
- [ ] **Step 5: 커밋** `git add sim/fake_robots/fake_robots/fake_workcell_node.py sim/fake_robots/test/test_ros_estop_arms.py` → `feat(fake_robots): 가짜 양팔 정지 때 강제 값 지움 · 기록, 정지 중 강제 입력 · 장애 처리 완료 거절 (ES-08 규칙 3 · 5)`

(Task 4의 `forced_error_wait` 시험이 `force_call`을 쓰므로 이 도우미를 파일 위쪽 도우미 묶음으로 옮겨 두고 Task 4에서는 그것을 가져다 씀.)

### Task 6: 가짜 양팔 — 해제 뒤 팔별 `ERROR` · `IDLE` (규칙 6)

**Files:**
- Modify: `sim/fake_robots/fake_robots/fake_workcell_node.py` — `_begin_estop`(해제 뒤 정리 표시), `_end_estop`(새)
- Test: `sim/fake_robots/test/test_ros_estop_arms.py`

**Interfaces:**
- Consumes: Task 4 `_Run.carry` · `_holding`, Task 1 `lost_record`.
- Produces:
  - `_begin_estop()`가 `_state_lock` 안에서 **팔마다** "치울 일이 있는가"를 가려 있는 팔만 `_forced_err`에 올리고 `_error_until=inf` · `_state=ERROR`로 둠(= `fault_resolved`까지 남는 `ERROR`, 이름은 옛 것이고 뜻이 같음). 이 팔은 해제 뒤에도 `ERROR`다. 기준:
    1. **작업 중이던 팔**: 상태가 `PICKING` · `PLACING`(움직이던 중이거나 쥔 채 바구니를 기다림).
    2. **쥔 팔**: `run.carry`에 있거나 `_holding`.
    3. **원래 고장이던 팔**: 상태 `ERROR`(이미 `_forced_err`이거나 담기 고장 뒤 `ERROR`).
    4. **기록을 잃은 경우**(`gate.lost_record`): 두 팔 모두(누가 무엇을 하던 중인지 알 수 없음).
    - 작업을 배정받지 않았고 쥔 것도 없고 고장도 아니던 팔은 `IDLE`로 돌아감(한 팔만 담다 멈췄으면 반대 팔은 `IDLE`). 열린 목표가 있다는 사실만으로 두 팔을 모두 `ERROR`로 두지 않음.
  - `_end_estop()`은 새로 켜는 것이 없음. 게이트가 풀리면 상태 보고의 `ESTOP` 덮어쓰기가 사라져 표시된 팔은 `ERROR`(`detail=ARM_FAULT`, `fault_resolved`까지), 나머지는 `IDLE`로 보임. 스스로 움직이지 않음(끝난 목표를 다시 열지 않음). 로그 한 줄. `fault_resolved`는 해제 뒤에 받음(강제 값이 이미 비어 있음).
  - 해제 뒤 새 목표: 기존 규칙대로 `_forced_err`가 남은 동안은 담지 않고 끝냄(`:338`, 사유 `CANCELED`). 정리된 팔(`IDLE`)만 있는 경우는 받음.

- [ ] **Step 1: 실패하는 시험**

```python
def test_workcell_release_with_nothing_open_goes_idle_and_stays_still(harness, tmp_path):
    estop, cell, seen = started_cell(harness, tmp_path)
    since = mark(seen)
    estop.send(True)
    assert wait_state(seen, ARMS, "ESTOP", 1.0, since)
    since = mark(seen)
    estop.send(False)
    assert wait_state(seen, ARMS, "IDLE", 1.0, since), "정리할 것이 없으면 쉼 상태"
    since = mark(seen)
    time.sleep(1.0)
    assert all(m.state == "IDLE" for a in ARMS for m in reports_of(seen, a, since)), \
        "해제만으로 움직이지 않음"
    assert cell.fill(A=1)[0].success is True, "새 목표는 받음"


def test_workcell_release_after_one_arm_only_fill_leaves_only_that_arm_in_error(
        harness, tmp_path):
    estop, cell, seen = started_cell(harness, tmp_path, seconds_per_item=1.0)
    handle, fb = cell.send(A=3)  # 왼팔만 작업을 받음
    assert wait_until(lambda: cell.node._state["arm_left"] == "PLACING", 10.0)
    estop.send(True)
    assert result_of(handle).reason == "ESTOP"
    since = mark(seen)
    estop.send(False)
    assert wait_state(seen, ("arm_left",), "ERROR", 1.0, since)
    assert wait_state(seen, ("arm_right",), "IDLE", 1.0, since), "작업 · 쥠 · 고장이 없던 팔"
    assert last(seen, "arm_left").detail == "ARM_FAULT"


def test_workcell_release_after_a_two_arm_fill_leaves_both_in_error_until_resolved(
        harness, tmp_path):
    estop, cell, seen = started_cell(harness, tmp_path, seconds_per_item=1.0)
    handle, _ = cell.send(A=4, C=4)
    assert wait_until(lambda: "PLACING" in cell.node._state.values(), 10.0)
    estop.send(True)
    assert result_of(handle).reason == "ESTOP"
    since = mark(seen)
    estop.send(False)
    assert wait_state(seen, ARMS, "ERROR", 1.0, since)
    since2 = mark(seen)
    time.sleep(2.5)  # 2초 보이고 지워지는 ERROR가 아님
    assert all(m.state == "ERROR" for a in ARMS for m in reports_of(seen, a, since2))
    assert resolve_call(cell.probe, "arm_left", "r2").accepted
    assert wait_until(lambda: last(seen, "arm_left").state == "IDLE", 2.0)


def test_workcell_arm_that_was_already_in_error_stays_in_error_after_release(harness, tmp_path):
    estop, cell, seen = started_cell(harness, tmp_path)
    for arm in ARMS:
        assert set_mode(cell.probe, arm, "TEST", f"t-{arm}").accepted
    assert force_call(cell.probe, "arm_left", "STATE", "ERROR", "x", "f1").accepted
    assert wait_state(seen, ARMS, "ERROR", 5.0)
    estop.send(True)
    assert wait_state(seen, ARMS, "ESTOP", 1.0)
    since = mark(seen)
    estop.send(False)
    assert wait_state(seen, ARMS, "ERROR", 1.0, since), "정지 전부터 ERROR였던 팔은 해제 뒤에도 ERROR"


def test_workcell_that_booted_during_a_stop_leaves_both_arms_in_error_on_release(
        harness, tmp_path):
    estop = EStopPub(harness)
    estop.send(True)  # 켜지기 전부터 정지: 정지 순간의 기록을 모름
    cell = Cell(harness, tmp_path, node_params=REQUIRED)
    seen = arm_states(cell)
    assert wait_state(seen, ARMS, "ESTOP", 5.0)
    since = mark(seen)
    estop.send(False)
    assert wait_state(seen, ARMS, "ERROR", 1.0, since), "기록을 잃었으므로 두 팔 모두 ERROR(결정 (b))"


def test_workcell_same_value_twice_changes_nothing(harness, tmp_path):
    estop, cell, seen = started_cell(harness, tmp_path, seconds_per_item=1.0)
    handle, _ = cell.send(A=3)
    assert wait_until(lambda: cell.node._state["arm_left"] == "PLACING", 10.0)
    estop.send(True)
    result_of(handle)
    assert wait_state(seen, ARMS, "ESTOP", 1.0)
    before = [(m.state, m.holding, m.gripper, tuple(m.forced)) for m in [last(seen, "arm_left")]]
    since = mark(seen)
    estop.resend(True)  # 같은 값 · 같은 stamp
    time.sleep(0.8)
    after = reports_of(seen, "arm_left", since)
    assert after and all((m.state, m.holding, m.gripper, tuple(m.forced)) == before[0]
                         for m in after), "정지 중 같은 값은 보유 · 오류 기록을 안 바꿈"
    estop.send(False)
    assert wait_state(seen, ("arm_left",), "ERROR", 1.0, since)
    since = mark(seen)
    estop.resend(False)
    time.sleep(0.8)
    assert all(m.state == "ERROR" for m in reports_of(seen, "arm_left", since)), \
        "해제 뒤 같은 값은 ERROR를 바꾸지 않음"
```

- [ ] **Step 2: 실패 확인** → Task 4까지의 `_begin_estop`은 팔별 `ERROR` 표시를 안 해서 해제 뒤 모두 `IDLE`로 보여 FAIL(`one_arm_only` · `two_arm` · `already_in_error` · `booted` 모두). `nothing_open`과 `same_value`의 첫 절반은 PASS할 수 있음.
- [ ] **Step 3: 구현** 위 Interfaces의 네 기준을 `_begin_estop`에 넣음. `lost_record`는 `_on_estop`이 `receive` 결과가 `STOP`일 때 `self._gate.lost_record`를 읽어 넘김. 기준을 한 곳(`_needs_cleanup(arm)`)에 모아 시험이 이름으로 확인할 수 있게 하되 새 장치는 더하지 않음.
- [ ] **Step 4: 통과 확인** `-k "release or already_in_error or booted or same_value"` PASS, 파일 전체 PASS. 회귀: `test_ros_force.py` · `test_ros_workcell.py`.
- [ ] **Step 5: 커밋** `git add sim/fake_robots/fake_robots/fake_workcell_node.py sim/fake_robots/test/test_ros_estop_arms.py` → `feat(fake_robots): 가짜 양팔 해제 뒤 팔별 쉼 상태 · 치울 일이 있으면 ERROR (ES-08 규칙 6)`

### Task 7: 가짜 출고 팔 — 구독 · 값 모름 · `ESTOP` 상태 · 정지 중 새 목표 · 교환 중단 · 단계별 쥔 값 (규칙 1 · 2 · 3)

**Files:**
- Modify: `sim/fake_robots/fake_robots/fake_arm_node.py` — 생성자(`:45-`, `FakeAdmin` `:66`), `_on_goal`(`:94`), `_publish_state`(`:118`), `_mode_mismatch`(`:130`)와 `_execute`(`:153`, `keep_going` `:165`, 단계 완료 `:184`, 취소 사유 `:171` · `:179`, 최종 상태 `:193-196`)
- Test: `sim/fake_robots/test/test_ros_estop_arms.py`

**Interfaces:**
- Consumes: `EStopGate`, `FakeAdmin(estop=)`.
- Produces:
  - 같은 파라미터 `estop_required`(기본 false, 켜질 때 로그), `self._gate`, 필요할 때만 `/safety/estop` 구독 `_on_estop`.
  - `_publish_state`: `self._gate.stopped`이면 `state=ArmState.STATE_ESTOP`(`detail` 빈 값).
  - **정지 중 새 목표**: 양팔과 같은 방식. 정지 중 `_on_goal`은 `_busy`를 건드리지 않고 수락해 요청 객체를 `self._unslotted`에 적고, `_execute` 입구에서 `_reject(handle, SwapBasket.Result.REASON_ESTOP)`로 끝냄(슬롯 소유가 아니면 `_busy`를 풀지 않음). 정지가 아닐 때 바쁘면 기존대로 `REJECT`. `_mode_mismatch` → `_reject(handle, reason)`로 합쳐 `ESTOP` → `MODE_MISMATCH` 순서.
  - **교환 도중 정지 기억**: (v0.4) 가짜 양팔과 같이 `_on_goal`에서 받을 때의 `stop_count`를 적고, `_execute` 입구에서 `stopped, now = self._gate.snapshot()`과 견주어 `stopped`이거나 `now != epoch`면 `ESTOP`으로 끝냄. 입구 검사 이후 `keep_going`은 `self._running() and not handle.is_cancel_requested and self._gate.snapshot() == (False, epoch)`로 정지(짧은 정지 · 해제 사이클 포함)를 놓치지 않음. 정지로 False가 된 갈래의 사유는 `REASON_CANCELED` 대신 `SwapBasket.Result.REASON_ESTOP`(정지를 취소보다 먼저). 이 노드는 `cancel_seconds`를 쓰지 않으므로 지연을 따로 건너뛸 곳이 없음.
  - **단계 확정(`_commit`)**: 단계 완료(`done.add(step)`)와 쥔 값 갱신을 `self._lock` 안에서 "`self._gate.snapshot() == (False, epoch)`일 때만" 함. 아니면 그 단계는 끝내지 않은 것으로 하고 사유 `ESTOP`. 정지 전이(`_begin_estop`)도 같은 `self._lock` 안에서 `dirty` 판정을 함. `sleep_until`이 기한에 닿아 True를 돌려도 `_commit`이 False면 완료로 세지 않음(`common.py:107`).
  - **단계별 쥔 값**(`estop_required=true`일 때만 상태 보고에 반영. false는 지금처럼 `gripper=OPEN`, `holding` 비움, 기존 시험 그대로): 
    | 순간 | holding | gripper |
    |---|---|---|
    | 쉼 · `TAKE_FULL` 진행 중(완료 확정 전) | False | OPEN |
    | `TAKE_FULL` 완료 ~ `PUT_EMPTY` 완료 확정 전(가득 찬 바구니를 쥠) | True | CLOSED |
    | `PUT_EMPTY` 완료 후 | False | OPEN |
    `self._held`로 들고 `TAKE_FULL` 완료 확정에서 켜고 `PUT_EMPTY` 완료 확정에서 끔. 정지로 끝난 목표는 `self._held`를 그대로 둠(쥔 채 멈춤). 결과의 `took_full` · `put_empty_done`은 확정한 단계만.
  - 시험 도우미: `start_ship(harness, tmp_path, params, mode="NORMAL", swap_seconds=None, **scenario)` → `(probe, client, seen)`. **`swap_seconds`는 `write_scenario`의 최상위 인자로 넘기지 않고 `arm={"swap_seconds": ..., "seconds_per_item": 0.4, "fail_rate": 0.0}` 안에 넣어** 시나리오 YAML의 `arm:` 블록으로 보냄(최상위 미등록 키는 `scenario.py:66`이 거절함). `FakeArmNode(parameter_overrides=harness.params(arm_id="arm_ship", scenario_file=scn, **params))`를 직접 만듦(`test_ros_arm.py`의 `start_arm`은 노드 파라미터를 못 넘기므로 고치지 않고 따로 둠). 상태 구독은 `contract.name("arm_state", arm="arm_ship")`, `seen = {"arm_ship": [...]}`로 맞춰 양팔과 같은 `wait_state` · `mark` · `reports_of`를 씀. `send_swap` · `ship_result` · `ship_mode`는 `test_ros_arm.py`의 `send` · `result_of` · `ship_mode`를 가져옴.

- [ ] **Step 1: 실패하는 시험**

```python
def test_ship_arm_unknown_value_reports_estop_and_ends_a_swap_with_estop(harness, tmp_path):
    probe, client, seen = start_ship(harness, tmp_path, REQUIRED, mode=None)  # 모드도 아직 모름
    assert wait_state(seen, ("arm_ship",), "ESTOP", 5.0)
    handle, _ = send_swap(client)
    result = ship_result(handle)
    assert result.success is False and result.reason == "ESTOP", "MODE_MISMATCH보다 먼저"
    assert result.took_full is False and result.put_empty_done is False


def test_ship_arm_without_a_stop_the_same_swap_finishes(harness, tmp_path):
    estop = EStopPub(harness)
    estop.send(False)
    probe, client, seen = start_ship(harness, tmp_path, REQUIRED, swap_seconds=2.0)
    assert wait_state(seen, ("arm_ship",), "IDLE", 5.0)
    handle, fb = send_swap(client)
    result = ship_result(handle)
    assert result.success is True and result.took_full and result.put_empty_done, "정지 없는 대조"


def test_ship_arm_estop_during_take_full_ends_aborted_with_nothing_taken(harness, tmp_path):
    estop = EStopPub(harness)
    estop.send(False)
    probe, client, seen = start_ship(harness, tmp_path, REQUIRED, swap_seconds=4.0)
    assert wait_state(seen, ("arm_ship",), "IDLE", 5.0)
    handle, fb = send_swap(client)
    assert wait_until(lambda: [f.feedback.phase for f in fb] == ["TAKE_FULL"], 5.0)
    res = handle.get_result_async()
    t0 = estop.send(True)
    assert wait_until(res.done, 1.0) and time.monotonic() - t0 < 1.0
    out = res.result()
    assert out.result.reason == "ESTOP" and out.status == 6, "취소 없이 정지: ABORTED"
    assert out.result.took_full is False and out.result.put_empty_done is False
    assert wait_state(seen, ("arm_ship",), "ESTOP", 1.0)
    now = last(seen, "arm_ship")
    assert now.holding is False and now.gripper == ArmState.GRIPPER_OPEN, "아직 안 쥐었음"


def test_ship_arm_estop_during_put_empty_holds_the_full_basket_and_keeps_took_full(
        harness, tmp_path):
    estop = EStopPub(harness)
    estop.send(False)
    probe, client, seen = start_ship(harness, tmp_path, REQUIRED, swap_seconds=4.0)
    assert wait_state(seen, ("arm_ship",), "IDLE", 5.0)
    handle, fb = send_swap(client)
    assert wait_until(lambda: [f.feedback.phase for f in fb] == ["TAKE_FULL", "PUT_EMPTY"], 5.0)
    res = handle.get_result_async()
    cancel = handle.cancel_goal_async()
    assert wait_until(cancel.done, 5.0)
    t0 = estop.send(True)
    assert wait_until(res.done, 1.0) and time.monotonic() - t0 < 1.0
    out = res.result()
    assert out.result.reason == "ESTOP" and out.status == 5, "취소 수락: CANCELED, 사유 ESTOP"
    assert out.result.took_full is True and out.result.put_empty_done is False
    assert wait_state(seen, ("arm_ship",), "ESTOP", 1.0)
    now = last(seen, "arm_ship")
    assert now.holding is True and now.gripper == ArmState.GRIPPER_CLOSED, "가득 찬 바구니를 쥔 채"
    time.sleep(1.0)
    assert last(seen, "arm_ship").holding, "정지 중 풀리지 않음"


def test_ship_arm_new_goal_during_a_stop_ends_with_estop_without_touching_the_busy_slot(
        harness, tmp_path):
    estop = EStopPub(harness)
    estop.send(False)
    probe, client, seen = start_ship(harness, tmp_path, REQUIRED, swap_seconds=4.0)
    assert wait_state(seen, ("arm_ship",), "IDLE", 5.0)
    first, _ = send_swap(client)
    estop.send(True)
    second, _ = send_swap(client)
    assert second.accepted
    assert ship_result(second).reason == "ESTOP"
    assert ship_result(first).reason == "ESTOP"


def test_ship_arm_a_stop_at_the_step_deadline_does_not_count_the_step(harness, tmp_path):
    """단계 끝 기한에 닿는 순간의 정지: 단계 완료를 정지 뒤에 확정하지 않는다."""
    estop = EStopPub(harness)
    estop.send(False)
    probe, client, seen = start_ship(harness, tmp_path, REQUIRED, swap_seconds=1.0)
    assert wait_state(seen, ("arm_ship",), "IDLE", 5.0)
    handle, fb = send_swap(client)
    assert wait_until(lambda: fb, 5.0)
    time.sleep(0.45)  # 첫 단계(0.5초) 끝 가까이
    estop.send(True)
    result = ship_result(handle)
    assert result.reason == "ESTOP"
    assert wait_state(seen, ("arm_ship",), "ESTOP", 1.0)
    held = last(seen, "arm_ship").holding
    assert held is result.took_full, "완료로 센 단계와 쥔 값이 어긋나지 않음(took_full ⇔ holding)"
    assert result.put_empty_done is False


def test_ship_arm_estop_not_required_ignores_the_signal(harness, tmp_path):
    estop = EStopPub(harness)
    probe, client, seen = start_ship(harness, tmp_path, {})
    estop.send(True)
    time.sleep(0.5)
    assert last(seen, "arm_ship").state != "ESTOP"
    handle, _ = send_swap(client)
    assert ship_result(handle).success is True
```

(단계 시험은 `swap_seconds=4.0`이면 단계당 2초. 시험이 `fb`의 `phase`로 단계를 확인한 뒤 정지를 보내 알려진 단계에서 멈춤. 마지막에서 둘째 시험 `...deadline...`의 `held is result.took_full` 한 줄이 이 PR의 "단계 확정 순서" 확인이며, 경합이라 3번 반복해 모두 일치하는지 본다.)

- (v0.4) `test_accept_stop_release_then_execute_ends_estop`(가짜 출고 팔, Task 3과 같은 차례): 결과 `reason == ESTOP`, `took_full` · `put_empty_done` 거짓, 바구니 바뀜 0.
- [ ] **Step 2: 실패 확인** → 파라미터 선언 없음 · 상태 `ESTOP` 없음으로 FAIL(`-rs`로 건너뜀 0 확인). 대조 시험은 PASS해야 함.
- [ ] **Step 3: 구현** 위 Interfaces대로. `_state` 직접 대입 방식(락 없음)은 그대로 두되 `_begin_estop` · `_commit`이 만지는 값(`_held` · `_estop_dirty` · 열린 목표 표시)은 `self._lock`으로 지킴.
- [ ] **Step 4: 통과 확인** `-k ship_arm` PASS. 회귀: `test_ros_arm.py` · `test_ros_force.py` 전체 기존대로(회귀 확인 표. `estop_required=false`에서 상태 보고의 `gripper` · `holding`이 그대로인지 포함).
- [ ] **Step 5: 커밋** `git add sim/fake_robots/fake_robots/fake_arm_node.py sim/fake_robots/test/test_ros_estop_arms.py` → `feat(fake_robots): 가짜 출고 팔 비상정지 구독 · 값 모름 정지 · 교환 중단 · 단계별 쥔 값 (ES-08 규칙 1 · 2 · 3)`

### Task 8: 가짜 출고 팔 — 강제 값 지움 · 정지 중 거절 · 해제 뒤 `ERROR` 유지와 새 교환 막기 (규칙 3 · 5 · 6)

**Files:**
- Modify: `sim/fake_robots/fake_robots/fake_arm_node.py` — `_begin_estop` · `_end_estop`(새), `_publish_state`, `_on_goal` · `_execute` 입구
- Test: `sim/fake_robots/test/test_ros_estop_arms.py`

**Interfaces:**
- Produces:
  - `_begin_estop()`: `self._lock` 안에서 `self._admin.forced_values.clear()`(`swap_fail` 포함)하고 지운 키를 로그 한 줄로 남김(규칙 5). `self._estop_dirty`를 켬: 열린 교환이 있음 · `_held`(쥐고 있음) · 상태 `ERROR`(원래 고장) · `gate.lost_record`인 경우 하나라도. 아니면 켜지 않음.
  - **`_estop_dirty`는 기존 일시 고장(`_state=ERROR` · `_error_until` · `_tick`의 `ERROR_HOLD_S` 2초 자동 해제)과 별개의 값**이다. `_tick` · `_show_error` · `_execute` 끝의 `self._state = STATE_IDLE`이 이 값을 지우거나 덮지 않는다(지연된 고장 타이머와 액션 종료의 `IDLE` 대입이 해제 처리를 덮는 일을 막음).
  - 상태 보고 우선순위: 게이트 정지 → `ESTOP`, 아니고 `_estop_dirty` → `ERROR`(`detail=ARM_FAULT`), 아니면 `_state`. **2초 자동 복귀는 없다**(결정 5). 해제 뒤 `_estop_dirty` 팔은 스스로 `IDLE`로 돌아오지 않음. 쥔 값(`_held`)은 그대로 보임.
  - **새 교환 막기**: `_estop_dirty`인 동안 새 교환 목표는 수락한 뒤 곧바로 끝냄(`_reject`, 슬롯을 잡지 않음). 사유는 `SwapBasket.Result.REASON_CANCELED`(계획 판단: 양팔이 강제 `ERROR` 중에 온 목표를 `CANCELED`로 끝내는 기존 관례와 같음. `ARM_FAULT`로 하면 fleet이 재시도 · 격리로 셀 수 있어 피함). `took_full` · `put_empty_done`은 False. 순서: `ESTOP`(게이트 정지) → 정리 상태(`_estop_dirty`) → `MODE_MISMATCH`.
  - 정지 중 `force`는 Task 2로 `ESTOP`. 해제 뒤 강제 값은 비어 있음. 이 노드에는 `fault_resolved` · `set_lock` 서버가 없으므로 정리 상태를 푸는 절차는 이 PR에 없음(락 서버가 생기는 실물 팔 비상정지와 함께, 아래 열린 질문).
  - 정리 상태를 락으로 푸는 절차는 **미검증**으로 5차 결과(시험 5)와 PR 설명에 적음(설계 6장 · 한계).

- [ ] **Step 1: 실패하는 시험**

```python
def test_ship_arm_estop_clears_forced_values_and_refuses_force(harness, tmp_path):
    estop = EStopPub(harness)
    estop.send(False)
    probe, client, seen = start_ship(harness, tmp_path, REQUIRED)
    assert wait_state(seen, ("arm_ship",), "IDLE", 5.0)
    assert ship_mode(probe, "TEST", "t1").accepted
    assert force_call(probe, "arm_ship", "CONDITION", "swap_fail", "TAKE_FULL", "f1").accepted
    assert wait_until(lambda: last(seen, "arm_ship").forced == ["swap_fail"], 5.0)
    estop.send(True)
    assert wait_until(lambda: last(seen, "arm_ship").forced == [], 1.0)
    assert force_call(probe, "arm_ship", "CLEAR", request_id="f2").reason == "ESTOP"
    assert force_call(probe, "arm_ship", "CLEAR", request_id="f9", robot_id="arm_left").reason \
        == "UNKNOWN_TARGET", "대상이 먼저"
    estop.send(False)
    time.sleep(0.6)
    assert last(seen, "arm_ship").forced == [], "해제 뒤에도 되살아나지 않음"
    assert force_call(probe, "arm_ship", "CLEAR", request_id="f2").reason == "ESTOP", \
        "해제 뒤 같은 번호 재전송은 처음 답"


def test_ship_arm_unknown_value_refuses_force_but_takes_set_mode(harness, tmp_path):
    EStopPub(harness)  # 값을 내지 않음
    probe, client, seen = start_ship(harness, tmp_path, REQUIRED, mode=None)
    assert wait_state(seen, ("arm_ship",), "ESTOP", 5.0)
    assert ship_mode(probe, "TEST", "t1").accepted
    assert force_call(probe, "arm_ship", "CONDITION", "swap_fail", "TAKE_FULL", "f1").reason \
        == "ESTOP"


def test_ship_arm_release_with_nothing_open_goes_idle_and_still_swaps(harness, tmp_path):
    estop = EStopPub(harness)
    estop.send(False)
    probe, client, seen = start_ship(harness, tmp_path, REQUIRED, swap_seconds=2.0)
    assert wait_state(seen, ("arm_ship",), "IDLE", 5.0)
    since = mark(seen)
    estop.send(True)
    assert wait_state(seen, ("arm_ship",), "ESTOP", 1.0, since), "정지 중에는 ESTOP"
    since = mark(seen)
    estop.send(False)
    assert wait_state(seen, ("arm_ship",), "IDLE", 1.0, since)
    since = mark(seen)
    time.sleep(0.8)
    assert all(m.state == "IDLE" for m in reports_of(seen, "arm_ship", since)), "스스로 안 움직임"
    handle, _ = send_swap(client)
    assert ship_result(handle).success is True


def test_ship_arm_release_after_a_cut_swap_stays_in_error_and_blocks_new_swaps(
        harness, tmp_path):
    estop = EStopPub(harness)
    estop.send(False)
    probe, client, seen = start_ship(harness, tmp_path, REQUIRED, swap_seconds=4.0)
    assert wait_state(seen, ("arm_ship",), "IDLE", 5.0)
    handle, fb = send_swap(client)
    assert wait_until(lambda: fb, 5.0)
    estop.send(True)
    assert ship_result(handle).reason == "ESTOP"
    since = mark(seen)
    estop.send(False)
    assert wait_state(seen, ("arm_ship",), "ERROR", 1.0, since)
    assert last(seen, "arm_ship").detail == "ARM_FAULT"
    time.sleep(4.0)  # 옛 2초 자동 복귀(ERROR_HOLD_S)보다 훨씬 길게 기다려도
    assert last(seen, "arm_ship").state == "ERROR", "스스로 IDLE로 돌아오지 않음(결정 5)"
    second, _ = send_swap(client)  # 새 교환도 막음
    assert second.accepted
    blocked = ship_result(second)
    assert blocked.success is False and blocked.reason == "CANCELED"
    assert blocked.took_full is False and blocked.put_empty_done is False
    assert last(seen, "arm_ship").state == "ERROR", "막힌 목표의 종료가 정리 상태를 덮지 않음"


def test_ship_arm_that_was_already_in_a_transient_error_stays_in_error_after_release(
        harness, tmp_path):
    estop = EStopPub(harness)
    estop.send(False)
    probe, client, seen = start_ship(harness, tmp_path, REQUIRED, swap_seconds=0.4, fail_rate=1.0)
    assert wait_state(seen, ("arm_ship",), "IDLE", 5.0)
    handle, _ = send_swap(client)
    assert ship_result(handle).reason == "ARM_FAULT"
    assert wait_state(seen, ("arm_ship",), "ERROR", 2.0), "고장 뒤 일시 ERROR(2초)"
    estop.send(True)
    assert wait_state(seen, ("arm_ship",), "ESTOP", 1.0)
    since = mark(seen)
    estop.send(False)
    assert wait_state(seen, ("arm_ship",), "ERROR", 1.0, since)
    time.sleep(3.0)  # 일시 고장 타이머(2초)가 끝난 뒤에도 정지가 만든 정리 상태는 남음
    assert last(seen, "arm_ship").state == "ERROR"


def test_ship_arm_that_booted_during_a_stop_leaves_error_on_release(harness, tmp_path):
    estop = EStopPub(harness)
    estop.send(True)
    probe, client, seen = start_ship(harness, tmp_path, REQUIRED)
    assert wait_state(seen, ("arm_ship",), "ESTOP", 5.0)
    since = mark(seen)
    estop.send(False)
    assert wait_state(seen, ("arm_ship",), "ERROR", 1.0, since), "기록을 잃어 ERROR(결정 (b))"


def test_ship_arm_same_value_twice_changes_nothing(harness, tmp_path):
    estop = EStopPub(harness)
    estop.send(False)
    probe, client, seen = start_ship(harness, tmp_path, REQUIRED, swap_seconds=4.0)
    assert wait_state(seen, ("arm_ship",), "IDLE", 5.0)
    handle, fb = send_swap(client)
    assert wait_until(lambda: len(fb) >= 2, 5.0)  # TAKE_FULL 끝나고 PUT_EMPTY 중
    estop.send(True)
    ship_result(handle)
    assert wait_state(seen, ("arm_ship",), "ESTOP", 1.0)
    keep = last(seen, "arm_ship")
    since = mark(seen)
    estop.resend(True)
    time.sleep(0.8)
    assert all((m.state, m.holding, m.gripper) == (keep.state, keep.holding, keep.gripper)
               for m in reports_of(seen, "arm_ship", since)), "같은 값은 보유 · 오류 기록을 안 바꿈"
    estop.send(False)
    assert wait_state(seen, ("arm_ship",), "ERROR", 1.0, since)
    since = mark(seen)
    estop.resend(False)
    time.sleep(0.8)
    assert all(m.state == "ERROR" for m in reports_of(seen, "arm_ship", since))
```

(`force_call`은 Task 5의 도우미를 그대로(`robot_id` 인자 포함), `ship_mode`는 `from test_ros_arm import ship_mode`. `start_ship(..., fail_rate=1.0)`은 `arm` 블록의 `fail_rate`로 넘기는 도우미 인자로 둔다.)

- [ ] **Step 2: 실패 확인** → 강제 값이 남고, 해제 뒤 `ERROR`가 없거나 2초 만에 `IDLE`로 풀려 FAIL.
- [ ] **Step 3: 구현** 위 Interfaces대로.
- [ ] **Step 4: 통과 확인** `-k ship_arm` PASS, 파일 전체 PASS. 회귀: `test_ros_arm.py` · `test_ros_force.py`(특히 `swap_fail` 두 건, 정지 아닌 상태의 일시 `ERROR` 2초 복귀).
- [ ] **Step 5: 커밋** `git add sim/fake_robots/fake_robots/fake_arm_node.py sim/fake_robots/test/test_ros_estop_arms.py` → `feat(fake_robots): 가짜 출고 팔 정지 때 강제 값 지움, 해제 뒤 ERROR 유지 · 새 교환 막기 (ES-08 규칙 3 · 5 · 6)`

### Task 9: 전체 시험 · 수집 검사 · 빌드 · 손 확인

**Files:** 바꾸는 파일은 시험 하나뿐(아래 첫 항목). 나머지는 확인만. 결과를 PR 설명에 적음.

- [ ] 두 팔을 함께 돌리는 시험 하나를 더함(RQ-F10 시험 표 S 줄의 가짜 팔 몫, 5초 정지): 양팔 + 출고 팔을 `estop_required=true`로 띄우고 운반 중 정지 전 진행을 확인한 뒤 `true` → 5초 → `false`. 기대: ① 정지 전 진행이 있음 ② 두 노드 모두 모의 동작이 1초 안에 멈추고 첫 `ESTOP` 보고도 1초 안(둘을 따로 기록) ③ 5초 동안 진행값이 더 안 변함 ④ 해제 뒤 자동 재개 없음(진행값 그대로, 새 목표 전까지) ⑤ 팔별로 `ERROR`/`IDLE`(작업하던 팔과 출고 팔 `ERROR`, 안 쓴 팔 `IDLE`) ⑥ `forced` 빔. 같은 시나리오를 정지 없이 돌린 **대조 실행**은 끝까지 진행하는 것으로 짝을 이룸. 이름 `test_both_arms_follow_one_estop_cycle`, 같은 파일. 커밋 `test(fake_robots): 가짜 양팔 + 출고 팔 정지 · 해제 한 주기 (ES-08)`. 실제 estop 노드가 포함된 연동 확인(설계 9장)은 다른 PR: `feat/e-stop-node`(시험 5 진입 조건 포함).
- [ ] 신규 시험 실행 건수 · 건너뜀 · 기존 실패를 **각각** 기록: `... pytest sim/fake_robots/test -q -rs` 출력에서 `test_estop_gate.py` · `test_fake_admin.py`(신규 3건) · `test_ros_estop_arms.py`의 passed · skipped · failed 수를 따로 적고, 신규 시험이 **건너뜀 0**인지 확인(도메인 · 탐색 범위 조건이 안 맞으면 조용히 건너뛰므로 `-rs`의 사유를 읽음). 기존 시험은 Task 0 기준선과 비교(알려진 실패 `test_an_arm_error_shows_only_after_the_result_went_out` 1건 외 새 실패 0).
- [ ] 같은 시험을 **CI와 같은 도메인**으로 한 번 더: `ROS_DOMAIN_ID=42 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST`(시험이 77을 박지 않았는지). `test_ros_check_interfaces.py`도 통과(가짜 모드 검사는 `not_in_fake` 항목을 건너뛰고 구독만 더해진 것은 문제 없음). 1.10 타입 · 상수(`EStop` · `STATE_ESTOP` · 두 `REASON_ESTOP`) import 확인은 Task 0 명령 그대로 한 번 더.
- [ ] `cd ~/iponic_ws && colcon build --packages-select fake_robots`(symlink 없이) 뒤, `PYTHONPATH` 없이 설치본으로 새 시험 파일 세 개(`test_estop_gate.py` · `test_fake_admin.py` · `test_ros_estop_arms.py`)를 한 번 더.
- [ ] `uvx "ruff==0.17.6" check sim/fake_robots/fake_robots/estop_gate.py sim/fake_robots/fake_robots/fake_admin.py sim/fake_robots/fake_robots/fake_workcell_node.py sim/fake_robots/fake_robots/fake_arm_node.py sim/fake_robots/test/test_estop_gate.py sim/fake_robots/test/test_fake_admin.py sim/fake_robots/test/test_ros_estop_arms.py` 새 지적 0.
- [ ] ROS 없는 수집 검사(CI pytest와 같은 조건, 이 PR은 브리지를 바꾸지 않으므로 오류 0이 그대로인지만): `env -u AMENT_PREFIX_PATH -u PYTHONPATH bash -c 'source ~/venv/iponic/bin/activate; PYTHONPATH=pc/fleet_core:pc/service_bridge python -m pytest --collect-only -q pc/service_bridge/test'` 오류 0. 새 pure 시험(`test_estop_gate.py`)이 ROS 없이도 수집되는지는 `env -u AMENT_PREFIX_PATH -u PYTHONPATH bash -c 'source ~/venv/iponic/bin/activate; PYTHONPATH=sim/fake_robots python -m pytest -q sim/fake_robots/test/test_estop_gate.py'` PASS로 확인.
- [ ] 손 확인(`ROS_DOMAIN_ID`는 6이 아닌 값 · `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST`, 두 노드를 각각 띄움):
  - 양팔: `ros2 run fake_robots fake_workcell_node --ros-args -p scenario_file:=<시나리오> -p estop_required:=true`. 켜질 때 로그에 `estop_required=True`. 값을 주기 전 `ros2 topic echo /arm_left/state --once`와 `ros2 topic echo /arm_right/state --once`가 모두 `state: ESTOP`.
  - 출고 팔: `ros2 run fake_robots fake_arm_node --ros-args -p arm_id:=arm_ship -p scenario_file:=<시나리오> -p estop_required:=true`. 값을 주기 전 `ros2 topic echo /arm_ship/state --once`가 `state: ESTOP`.
  - 값 넣기: `ros2 topic pub --once --qos-reliability reliable --qos-durability transient_local /safety/estop fleet_interfaces/msg/EStop "{active: false, source: ADMIN, stamp: {sec: 1}}"` 뒤 `/arm_left/state` · `/arm_right/state` · `/arm_ship/state`가 모두 `IDLE`. 이 PR에는 실행 인자(launch) 연결이 없으므로 `fakes.launch.py`로는 켜지 않음(ES-10 · 결정 1, `feat/e-stop-node` 몫).
- [ ] PR 설명에 적을 것: 시험 결과(위 명령과 건수), 계획 판단 목록(아래), `estop_required` 기본값이 false이고 launch 연결 · 대역 선택 인자는 `feat/e-stop-node`라는 점, **출고 팔이 해제 뒤 `ERROR`로 남고 락으로 복귀하는 절차는 미검증**이라는 점, 리뷰어 박정욱 님, "`ci-ros` 라벨은 사용자가 붙임".

---

## 설계 절 → Task 대응

| 설계 | 이 PR |
|---|---|
| 1장 팔 실물 줄 · 하지 않는 것(팔 락 서버) | 범위 밖 확인: Task 0 · Global Constraints(락 서버 없음, F-43) |
| 2장 구성 "로봇" 줄(가짜 팔 둘) | Task 3 ~ 8 |
| 2장 정지 · 해제 흐름 | 로봇 쪽 반응만 Task 4 · 6 · 8. estop 노드 · 브리지 · fleet은 다른 PR |
| 3장 contract 1.10 | 바꾸지 않음. `EStop` · `STATE_ESTOP` · `REASON_ESTOP` · 거절 순서를 쓰기만 함(Task 2 · 3 · 7) |
| 4장 · 5장 · 6장(브리지 · 주문 코어 · 화면) | 다른 PR(`feat/e-stop-bridge-web` · `feat/e-stop-core-fleet`) |
| 7장 ES-08 줄 | Task 1 ~ 8 전부 |
| 7장 ES-06 · ES-07 · ES-09 · ES-10 | 다른 PR(ES-10 실행 파일의 `estop_required:=true` 전달은 `feat/e-stop-node`) |
| 8장 마감 · 모드 전환 | 다른 PR |
| 9장 "뒤" 줄(4 뒤, 박정욱 님 리뷰) | Task 0 · 담당 줄 |
| 9장 시험 5의 "가짜 팔" 칸(1초 안 실제 정지) | Task 4 · 7 · 9(자동 시험까지. 정지 없는 대조 · 5초 무진행 포함. 실제 estop 노드 포함 연동은 `feat/e-stop-node`) |
| 10장 "가짜 팔" 줄 | Task 3 ~ 9 (아래 시험 대응표) |
| 11장 한계 1 · 7 · 8 | 해당 없음(가짜 팔 락 없음 · 통신 끊김 감지 없음). 한계 8(모의 동작 정지와 상태 보고를 구분)은 Task 4 · 7 · 9가 따로 잼. 출고 팔 해제 뒤 `ERROR`의 락 복귀는 "미검증"으로 PR 설명에 적음 |
| 12장 결정 1 묶음 | 아래 메모 |

**RQ-F10 표 "가짜 팔(F-43)" 칸 → 시험**

| 규칙 | 요청 문서 칸 | 시험 |
|---|---|---|
| 1 | 값 모르면 정지, `estop_required` · 로그 | Task 1(순수), Task 3 `test_workcell_unknown_value_*` · `test_workcell_first_false_*`, Task 5 `test_workcell_unknown_value_also_refuses_commands`, Task 7 `test_ship_arm_unknown_value_*` |
| 2 | 열린 목표를 `ESTOP`으로 끝내고 상태 `ESTOP`, 자세 · 쥔 것 유지 | Task 4 전부(취소 대기 중 정지 · 취소 없는 정지 · 쥔 것 정확히 · 보존 · 단계 확정 · 5초 무진행 · 대조), Task 7 `test_ship_arm_estop_during_*` · `*_deadline_*` |
| 3 | 목표 · `force`(`CLEAR` 포함) 거절, `set_mode` 받음, 양팔 `fault_resolved` 거절(대상 확인 먼저, 처음 답 기억) | Task 2, Task 3(정지 중 새 목표), Task 5 `*_refuses_force_*` · `*_fault_resolved_checks_*`, Task 7 `*_new_goal_during_a_stop_*`, Task 8 첫 두 건 |
| 5 | 강제 값 지움(공유 강제 값 · `_forced_err`를 어떻게 둘지) + 사건 로그 | Task 5 `test_workcell_estop_clears_forced_values_for_good_and_logs_it`, Task 8 첫 건. `_forced_err`는 `CLEAR`처럼 둠 |
| 6 | 쥔 채 · 담기 · 교환 도중 · 전부터 `ERROR` · 확인 불가면 `ERROR`, 아니면 `IDLE`(팔별) | Task 6 여섯 건(한 팔만 · 두 팔 · 원래 `ERROR` · 기록 잃음 · 같은 값), Task 8 `release_*` · `already_in_a_transient_error` · `booted_*` · `same_value_*` |
| (R 줄) | `estop_required=false`로 기존 시험 그대로 | 기존 시험 전부(Task 9) + Task 3 · 7 `*_not_required_ignores_the_signal` |
| (S 줄) | 가짜 팔 몫 | Task 9 `test_both_arms_follow_one_estop_cycle` |

## 계획 판단과 열린 질문

**계획 판단(구현자가 다시 묻지 않고 따름, PR 설명에 적음)**

1. 브랜치 이름 `feat/e-stop-fake-arm`.
2. 구독은 `estop_required=true`일 때만 만듦. false면 신호가 와도 무시(기존 동작 그대로라 기존 시험이 바뀌지 않음).
3. 판단을 `estop_gate.py`로 따로 뗌: 두 노드가 같은 규칙을 따르고 ROS 없이 시험할 수 있음. 정지 횟수(`stop_count`)와 `snapshot()`도 여기서.
4. 해제 뒤 `ERROR`는 **팔마다** 가름: 작업 중이던 팔 · 쥔 팔 · 원래 고장이던 팔 · (기록을 잃었으면 두 팔 모두)만 `ERROR`, 아니면 `IDLE`. 열린 목표 하나로 두 팔을 모두 `ERROR`로 두지 않음.
5. 양팔의 해제 뒤 `ERROR`는 기존 강제 ERROR의 표시(`_forced_err`)를 재사용해 `fault_resolved`까지 남김. **가짜 출고 팔은 해제 뒤 `ERROR`로 남기고 2초 자동 복귀를 넣지 않음**(결정 5). 이 정리 상태는 기존 일시 고장 타이머(`_error_until` · `_tick`)와 별개 값(`_estop_dirty`)이라 서로 덮지 않음. 그동안 새 교환도 막음(사유 `CANCELED`, 양팔의 강제 `ERROR` 관례와 같음).
6. 켜질 때 이미 정지(첫 값이 `true`)였던 팔은 정지 순간의 기록이 없어 해제 뒤 `ERROR`(규칙 6 "노드가 다시 켜져 기록을 잃음"). 그대로 둠(결정 (b)).
7. 비상정지 상태 보고는 5 Hz 주기를 기다리지 않고 값을 받는 즉시 한 번 더 냄(1초 기준).
8. 정지 중 새 목표는 수락한 뒤 `ESTOP` 결과로 곧바로 끝내고 작업 슬롯을 건드리지 않음(ROS 목표 접수 응답에 사유 칸이 없음). 슬롯 소유는 `goal_callback`에 준 요청 객체와 `handle.request`가 같다는 점으로 가림(Task 3 Step 2에서 확인).
9. 목표별 정지 기억은 등록 때 `stop_count`를 적어 두고 결과를 확정할 때 비교하는 방식. 단계 시작 · 완료 · 수량 반영은 정지 전이와 같은 락 안에서 "정지가 아닐 때만" 확정.
10. 출고 팔의 쥔 값은 `estop_required=true`일 때만 단계별로 보고(Task 7 표). false는 기존 `gripper=OPEN` 고정 그대로.

**열린 질문**

| 상황 | 제안 |
|---|---|
| 가짜 팔이 정지 중에 켜지면(첫 값 `true`) 해제 뒤 팔이 `ERROR`가 되어 [장애 처리 완료]가 필요함(출고 팔은 풀 길이 없음). | **결정(12-17)**: 그대로 둠(결정 (b)). 정상 시작 시험 5는 estop 노드를 `active=false` 상태로 먼저 띄운 뒤 가짜 팔을 켬(`feat/e-stop-node`의 실행 절차). `BOOT` 정지는 별도 시험. |
| 가짜 출고 팔의 해제 뒤 `ERROR`가 2초 만에 풀리면 실물 Phony의 "락 해제 → 정리 → 잠금으로만 풀림"과 다름. | **결정(12-17, 결정 5)**: 2초 자동 복귀를 넣지 않고 `ERROR`와 새 교환 막기를 유지. 락으로 복귀하는 절차는 "미검증"으로 PR 설명과 시험 5 결과에 적음. 락 서버는 실물 팔 비상정지(다음 회차)와 함께. |
| `FakeAdmin` · `fake_pode_node` · `pode_fsm`에 박정욱 님 ES-06이 이미 비슷한 장치를 넣었으면 이 계획의 `estop` 인자 · 상수가 겹침. | Task 0에서 `dev`를 보고 겹치면 박정욱 님 것을 쓰고 Task 2를 줄임(순서 `ESTOP` → 모드 확인은 같음). `98aba33`의 `FakeAdmin.force`에는 없음. |
| 이 PR이 ES-10 시험 5의 "가짜 팔" 칸을 채우려면 `estop_required:=true`로 띄우는 실행 파일이 필요함. | **결정(12-17, 결정 1)**: `pc.launch.py` → `fakes.launch.py` → 노드 파라미터 전달과 대역 선택 인자는 `feat/e-stop-node`가 만들고, 실제 로봇 노드가 값을 받는지 확인하는 것이 시험 5 진입 조건. 이 PR은 파라미터 이름과 기본값(false)만 맞춤. 시험 5 결과 표기는 설계 9장 판정 말(자동 확인만 했으면 **자동 확인**). |
| 정지로 막힌 새 교환의 사유를 `CANCELED`로 둠(계획 판단 5). 박정욱 님이 `ARM_FAULT` 등 다른 사유를 원하는지. | 리뷰에서 확인. 바뀌면 Task 8 사유 한 곳과 시험 한 줄만 바뀜. |

**결정 1 묶음을 넣기로 하면 더할 곳(이 PR 본문에는 넣지 않음)**: 팔 락은 이번 회차에 다루지 않으므로(F-43 · H-14 · S-6) 결정 1 묶음이 이 PR을 바꾸지 않음. 가짜 팔 락 서버(`/{arm}/set_lock`)는 8회차 실물 팔 비상정지와 함께이고, 만들게 되면 `fake_admin.mount`의 `set_lock`을 두 노드에 붙이고(`fake_workcell_node.py` 서비스 등록부 · `fake_arm_node.py:67-69`) 정지 중 락 변경에 움직임이 따를 때만 `ESTOP`으로 거절하며, 해제 뒤 정리 상태(`_estop_dirty`)는 락 해제 → 잠금으로 풀리게 함(이때 처음으로 출고 팔의 복귀 절차를 검증).

## 계획 판 기록

| 판 | 날짜 | 내용 |
|---|---|---|
| v0.1 | 2026-12-17 | 처음 씀(설계 v0.2 · 요청 문서 2-2 v4 · 기준 코드 `cbc8583`) |
| v0.2 | 2026-12-17 | codex 계획 검토 반영, 사용자 결정 1 ~ 6. 머리: 기준 코드를 `98aba33`(`git -C /home/ane/dev_ws/roscamp-work show`)로, 브랜치는 `roscamp-work`에서 `origin/dev` 기준, 범위 · 회귀 확인 표 신설. **Task 0**: 경로 · 브랜치 · 기준선 기록, 병합 조건을 contract 1.10 확인으로. **Task 1**: `stop_count` · `snapshot()`. **Task 2**: `fault_resolved`에 `UNKNOWN_TARGET → ESTOP → 기존 조건`과 처음 답 기억. **Task 3**: 정지 중 새 목표는 수락 뒤 `ESTOP`으로 끝내고 슬롯 안 건드림, `since` 기반 새 메시지 대기, 첫 `false`는 `ESTOP → IDLE` 전이를 봄. **Task 4**: 취소 대기 · `ERROR_FIRST_S` 대기를 정지로 깸, 목표별 `stop_count` 기억, 단계 확정 락(`_commit`), 취소 수락 여부별 ROS 최종 상태(`CANCELED`/`ABORTED`) + 사유 `ESTOP`, 쥔 것 정확한 수량, 정지 없는 대조 · 5초 무진행 · 모의 정지와 첫 `ESTOP` 보고 시각 분리, 팔별 `ERROR` 표시는 Task 6으로. **Task 5**: 공통 응답 네 칸 · 대상 확인 먼저 · 해제 뒤 같은 번호 재전송, 값 모름 상태의 관리 명령, 강제 값 지움 로그. **Task 6**: 팔별 판정(작업 · 쥠 · 원래 고장 · 기록 잃음)으로 바꾸고 한 팔만 담던 중이면 반대 팔 `IDLE`, 기존 `ERROR`와 같은 값 재수신(같은 `stamp`) 시험, Task 4의 `ERROR` 시험을 구현이 들어가는 Task로 옮김. **Task 7**: 정지 중 새 목표, 단계별 쥔 값(`holding` · `gripper`) 표와 `took_full` · `put_empty_done` 조합 시험, 단계 확정 락, `swap_seconds`를 YAML `arm` 블록으로 넣는 `start_ship`. **Task 8**: 2초 자동 복귀를 빼고(결정 5) `_estop_dirty`를 기존 일시 고장 타이머와 분리, 해제 뒤 `ERROR` 유지 · 새 교환 막기 · 원래 `ERROR` · 같은 값 재수신 · 값 모름 명령 거절 시험. **Task 9**: 신규 건수 · 건너뜀 · 기존 실패 따로 기록, CI 도메인 42 재실행, 정지 전 진행 · 5초 무진행 · 대조 실행, 출고 팔 손 확인 명령. 열린 질문 4건을 결정(12-17)으로 닫음. `estop_required` 전달 경로는 `feat/e-stop-node` 몫으로 옮김(결정 1). Minor 둘 모두 반영 |
| v0.3 | 2026-12-17 밤 | 기준 `6220897`. #79 · #81의 `AdminState` 비상정지(`estop_required` · `set_estop` · `_stopped_or_other`)를 Task 2가 씀 — 새 `estop` 인자 · 상수 없음, 노드 콜백에서 `EStopGate`와 `admin.set_estop`을 함께, 남는 구현은 `fault_resolved`. 12-18 시험판은 시험용 브랜치에 합쳐 시험 DB에서만 |
| v0.4 | 2026-12-17 밤 | Codex 문서 · 계획 검토 2 반영, 사용자 "세 가지 모두 진행". 목표별 정지 횟수를 받을 때(`_on_goal`) 적음 — 수락과 실행 사이 정지 · 해제를 놓치지 않게(Task 3 · 4 · 7). 시험 `test_accept_stop_release_then_execute_ends_estop`(두 노드, 노드 메서드를 차례로 불러 수락 → 정지 → 해제 → 실행) |
