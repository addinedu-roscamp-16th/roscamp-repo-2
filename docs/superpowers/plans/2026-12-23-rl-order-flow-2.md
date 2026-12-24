# RL 상품(`box_blue`) 주문 처리 — 계획 2: 주문 코어 RL 처리기 · 노드 연결 · [RL 바구니 준비] Implementation Plan (v0.6)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** RL 운영(`stand_enabled = true`)에서 주문판의 RL 운반 건을 시작 조건(S-1 ~ S-7)이 맞을 때 하나씩 `StandBox`로 보내고, 결과를 기존 운반 건 사유 · 알림 · 관리 버튼으로 처리하며, [RL 바구니 준비]를 화면부터 주행 관제까지 잇는다.

**Architecture:** 판단은 ROS 없는 새 모듈 `fleet_core/orders/stand.py`의 `StandFlow` 하나에 모은다. 시작 조건 · 결과 대응 · 시간 한도 · 시도 번호를 맡는다. 주문 코어(`orchestrator.py`)가 `StandFlow`를 들고 주문판에서 후보를 골라 주고, 보고 · 보류 · 버튼을 기존 꼴로 낸다. 매니저는 틱마다 RL 자리를 한 번 부른다(Pode 반복 밖). 노드(`fleet_manager_node.py`)는 `StandBox` 액션 클라이언트, `/arm_ship/stand_state`의 신선도 판정(값이 바뀔 때만 코어에 "준비됨" 참 · 거짓), `/fleet/rl_basket_ready` 서비스를 맡는다. 브리지는 관리 명령 하나 · DB 동작 하나 · 버튼 하나를 더하고, `arm_ship` 운반 건 화면 글 둘을 고친다.

**Tech Stack:** Python 3.12(ROS 없는 `fleet_core`, rclpy 노드), psycopg 3 · PostgreSQL, 바닐라 JS(헤드리스 시험)

**Spec:** `reports/스프린트_7회차/설계_RL상품_StandBox_적재_2026-12-19.md`(6판, 3 · 4 · 8-3 · 8-4장) + `reports/스프린트_7회차/개발요청_fleet_RL상품_7회차_2026-12-19_AI용.md`(RL-F1 ~ F8) + `reports/스프린트_7회차/개발요청_백엔드_RL상품_7회차_2026-12-19_AI용.md`(RL-B3 · B4). 인터페이스는 PR #103(contract 1.11, 명세 v0.28).

**계획 판:** v0.6 (2026-12-23, 채희주 님 `feat/fleet-rl-lock`을 합치고 `stand_state` 구독 · 값을 하나로 맞춤, 이력 참고). v0.5 (2026-12-23, PR #106 채희주 님 검토 반영: 판단 4 좁힘 — 움직인 뒤의 `NOT_READY`는 보류, 사용자 확정). v0.4 (2026-12-23, 브랜치 전체 검토 반영: 판단 12 · 13 더함. 판단 12는 사용자 확정). v0.3 (2026-12-23, codex 검토 반영 · 사용자가 제안안 승인: 보낼 때 `FILLING` 보고, `request_id`에 `boot_id` 유지, S-7 넓힘 유지. v0.3은 decision-scout 지적 반영). 열린 것 1 · 2 · 3 · 4 · 6과 판단 3 · 7 · 11은 정함(12-23 사용자 답). 회신 문서는 미리 보내지 않고 PR 담당자 검토로 받는다.

## Global Constraints

- **브랜치(열린 것 3의 제안):** `origin/feat/rl-order-flow`(#97, `0a8ed279`)에서 `feat/rl-order-flow-2`를 만들고 `origin/feat/rl-standbox-interface`(#103, `e5665e9e`)를 merge commit으로 합친다(12-23 `git merge-tree` 충돌 없음). worktree `/home/ane/dev_ws/roscamp-rl-flow2`. PR base는 #97 브랜치, #97 · #103 병합 뒤 `dev`로 바꾼다.
- **contract는 1.11 그대로.** `stand_box`(`/{arm}/stand_box`, `StandBox`, arm `arm_ship`) · `stand_state`(`/{arm}/stand_state`, `ArmState`, `STATE`) · `rl_basket_ready`(`/fleet/rl_basket_ready`, `RobotCommand`, `not_in_fake`). 이름은 contract에서 읽는다. 사유 코드 표 · 상태 전이 · 알림 코드 표는 바꾸지 않는다.
- **새 설정 둘(`common/params.py` 기본값 + `OPTIONAL`, `data/fleet_params.yaml` · `data/fleet_params_real.yaml` 152행 `stand_kinds` 다음):** `stand_enabled: false`(bool), `stand_timeout_s: 360.0`. 다른 값은 기존 것을 쓴다: `robot_timeout_settle_s`(결과 모름 판단), `arm_cancel_wait_s`(취소 뒤 기다림), `arm_retry_wait_s` · `move_retry_limit`(시작하지 못함 재시도).
- **보고의 `robot`은 늘 `"arm_ship"`.** 빈 값은 재배정 대기 뜻이라 쓰지 않는다. 단, [접수됨으로 되돌림]의 `RECEIVED` 보고는 기존 `_detached_command` 그대로(robot `""`).
- **운반 건 사유는 기존 넷만:** `PICK_FAILED` · `RECOGNITION_ERROR` · `ARM_FAULT` · `ESTOP`. `STAND_FAILED`는 `PICK_FAILED`로 바꾸고, 원래 사유 · 마지막 `phase` · `box_at`은 사건 `detail`에 남긴다(`"{reason} phase={phase} box_at={box_at}"`).
- **알림은 기존 코드만:** `FILL_FAILED`(ERROR) · `ARM_ERROR`(ERROR)가 관리자 알림이다(브리지 `ALERT_CODES`, `fleet_events.py:25`). 일시 중지는 사건 `FILL_PAUSED`(WARN)로 남기되 브리지는 알림으로 받지 않고(`SKIPPED`), 화면은 운반 건 상태로 보인다. 결과 모름도 `FILL_FAILED`이고 `ARM_NO_RESULT`는 쓰지 않는다(`detail` 앞에 `"no result"`).
- **시도 번호와 `request_id`(판단 7, 사용자 확정):** 코어는 `(trip_id, attempt)`로 구분한다. attempt는 `StandFlow` 안에서 운반 건과 상관없이 1부터 늘기만 한다(`reset()`에도 되돌리지 않음 → 리셋 전 늦은 콜백이 새 작업과 겹치지 않음). 노드가 `request_id = f"{trip_id}#{boot_id}.{attempt}"`로 만든다(`boot_id`는 Hello에 쓰는 `self._fleet_boot_id`, `fleet_manager_node.py:228`). IR-20의 UUID 표기 · #103 액션 주석("trip_id + 시도 번호")과 다른 예외이고, 세우기 노드가 이 값을 문자열 키로만 쓰는지 회신 문서로 채희주 님께 확인을 요청한다(열린 것 6).
- **보고 시점(판단 4, 사용자 확정):** `StandCmd`를 내기 바로 앞에 `FILLING`을 보고한다(같은 출력 묶음에서 보고가 먼저). 시작 여부는 feedback이 아니라 결과 코드로만 가린다. 관제가 다시 켜지면 DB가 `FILLING`이라 Hello가 `HELD(FLEET_RESTART)`로 보류하므로 같은 건을 두 번 싣지 않는다. 시작하지 못함(`NOT_READY` 등)이어도 DB는 `FILLING`으로 두고 같은 건을 다시 보낸다.
- **비상정지 · 정지 중에는 새 `StandBox`가 없다.** 취소(`StandCancelCmd`)는 막지 않는다. 매니저의 비상정지 미발송 goal 제거(`manager.py:494`)는 `StandCmd` · `StandCancelCmd`를 지우지 않는다(노드의 `_goal_blocked`가 `StandCmd`를 막고 `REJECTED`를 돌려준다).
- **비상정지가 강제 종료보다 앞선다.** 같은 작업에 둘이 겹치면 비상정지로 판정하고, 정지로 취소한 작업에 온 강제 종료는 기존 Pode 거절 글 꼴(`orchestrator.py:991`)로 거절한다. 취소와 엇갈려 온 성공은 `SHIPPED`(실제로 실린 것을 따름).
- **화면 글:** 내부 이름(`fleet` · `arm_ship` · `STAND_LOAD` · `box_blue` · 원시 사유 코드)을 쓰지 않는다. 버튼 글 `"RL 바구니 준비"`(설계 3-1), 확인 창 줄은 설계 3-1의 1 ~ 3을 줄인 것.
- **시험 명령:**
  - 주문 코어(ROS 없음, CI와 같음): `PYTHONPATH=pc/fleet_core ~/venv/iponic/bin/python -m pytest pc/fleet_core/test -q`
  - 노드(ROS, 열린 것 4: 별도 작업 공간): 처음 한 번 `mkdir -p ~/rl2_ws/src && ln -sfn /home/ane/dev_ws/roscamp-rl-flow2 ~/rl2_ws/src/roscamp-repo-2`. 그다음 `source /opt/ros/jazzy/setup.bash && cd ~/rl2_ws && colcon build --packages-up-to fleet_manager && colcon test --packages-select fleet_manager --pytest-args -k stand`(`--symlink-install` 쓰지 않음, `~/iponic_ws`는 시험 세션이 쓰므로 건드리지 않음)
  - 브리지: `IFP_PG_DSN=service=ifp_test_admin PYTHONPATH=pc/fleet_core ~/venv/iponic/bin/python -m pytest pc/service_bridge/test -q`(한 번에 하나), ROS 쓰는 `test_command_sender.py`는 ROS를 source한 셸에서
  - 주문 DB: `IFP_PG_DSN=service=ifp_test_admin ~/venv/iponic/bin/python -m pytest design/db/tests -q`
  - 화면: `bash pc/service_bridge/service_bridge/web/static/test/run_headless.sh` → `결과: 통과 N · 실패 0`
  - ROS 없는 수집(CI와 같게): `env -i HOME="$HOME" PATH=/usr/bin:/bin PYTHONPATH=pc/fleet_core ~/venv/iponic/bin/python -m pytest pc/fleet_core/test pc/service_bridge/test --collect-only -q`
  - 린트: `uvx "ruff==0.17.6" check <바뀐 py>`
- **새 파이썬 시험:** 모듈 맨 위에서 `rclpy` · `fleet_interfaces`를 가져오지 않는다(노드 시험 제외).
- **커밋:** 경로를 적어 `git add`. 끝 줄 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. `design/*` · `docs/설계/*` · `docs/superpowers/*`는 훅 절차(decision-scout · spec-reviewer → `--mark`)라 컨트롤러가 커밋한다. push · PR은 사용자 요청 뒤. `ci-ros` 라벨 붙이지 않음(ROS 시험 결과는 PR 본문에).
- **DB:** `order_db.sql` 손으로 고치지 않음. 시험 DB 외(`ifp_test` · `ifp_mode_test`)는 건드리지 않음. 포트 8000 · 8100 쓰지 않음.

## Review Focus

1. **바구니 준비 전에 RL 운반 건이 여럿 쌓임.** [RL 바구니 준비] 한 번에 하나만 시작하고, 성공 뒤에는 다음 건이 `RECEIVED`로 남는다. (Task 2 `test_one_box_per_basket`)
2. **실패로 멈춘 RL 운반 건(`FILLING_PAUSE` · `HELD`)이 남아 있는데 다른 RL 운반 건이 시작됨.** 작업대 위 상자는 그 건의 것이므로 열린 RL 운반 건이 있으면 새로 시작하지 않는다(S-7, 계획 판단 3). (Task 3 `test_open_rl_trip_blocks_next`)
3. **비상정지 중 결과가 성공으로 옴.** 취소했어도 `success`면 `SHIPPED`, 아니면 `HELD(ESTOP)`. 그 보류는 해제 때 바구니 확인 대기를 걸지 않는다(`arm_ship`은 Pode가 아님). (Task 3 `test_estop_hold_not_basket_check`)
4. **관제를 다시 켠 뒤 같은 운반 건을 다시 보냄.** 보낼 때 `FILLING`을 먼저 보고하므로 재시작 뒤 그 건은 보류로 오고, 세우기 노드가 옛 결과를 되돌려 주지 않게 `request_id`에 `boot_id`가 들어간다. (Task 3 `test_filling_reported_before_send`, Task 4 `test_stand_request_id_has_boot`)
5. **`stand_state`가 1.5 s 넘게 끊김 · `ERROR` · 모드 다름 · 락 풀림.** 어느 하나면 시작하지 않고, 이미 보낸 작업은 그대로 결과를 기다린다. (Task 4 `test_stand_ready_flags`, Task 2 `test_not_ready_does_not_cancel`)
6. **수락 뒤 feedback과 결과를 모두 잃음.** 시작하지 못함으로 보고 다시 보내면 두 번 실릴 수 있다. 결과 모름은 `HELD(ARM_FAULT)` + `FILL_FAILED`. (Task 2 `test_no_result_holds`, Task 4 `test_stand_result_lost_after_accept`)
7. **`requeue_trip`의 답이 `LATE_REPORT`.** RL 보류가 풀리면 S-7이 다음 건을 연다. 승인(`APPLIED` · `DUPLICATE`) 전에는 보류가 남는다. (Task 3 `test_rl_hold_kept_until_applied`)

## 지금 코드에서 확인한 것 (`feat/rl-order-flow` `0a8ed279` + #103 `e5665e9e`)

| 무엇 | 자리 | 이 계획에서 |
|---|---|---|
| RL 운반 건 배차 제외(#97 K-2) | `orders/orchestrator.py:1533-1546` `_waiting_orders`(`stand_kinds`), `params.py:191-192` | 그대로. 후보 고르기는 Task 3 |
| 주문판 · 정리 | `on_order_board` `:249-285`(정리 `:261-269`), `_final` `:184`, `_detached` `:188`, `_revived` `:191` | Task 3 |
| Pode 묶음 보고 | `_report_trip` `:1445-1452`, `_report_final` `:1476-1496`(둘 다 Pode 기록을 읽음 → RL엔 못 씀) | RL은 `ReportTripCmd` · `ReportOrderCmd`를 직접 냄 |
| 보고 형 | `common/commands.py:144-153` `ReportOrderCmd`, `:172-178` `ReportTripCmd`, `EventOut` `:182-188` | 그대로 |
| 떨어진 보류 · 되돌림 | `orders/recovery.py:36-44` `_DetachedHold`, `_like_revived` `:145-153`, `_detached_command` `:192-223`, `_detached_applied` `:235-260` | RL `HELD`를 여기에 넣고 `_like_revived`에 `arm_ship` 보류를 더함 |
| 모드 전환 · 리셋 | `manager.py:520-529` `switch_waits`, `:556-559` `reset_orders` → `on_reset` | RL 작업을 기다림 · `StandFlow.reset()` |
| RL 주문판 거르기(#97) | 브리지 `list_board_trips`는 같은 주문 일반 건이 끝나기 전 RL 건을 뺌, `list_open_trips`는 그대로(`test_board_trips.py:222-231`) | 후보는 주문판에서만 고름(RL-F2 복구 조건) |
| 알림 코드 | 브리지 `core/fleet_events.py:25` `ALERT_CODES`(`FILL_PAUSED` · `ARM_NO_RESULT` 없음) | `FILL_FAILED` · `ARM_ERROR`만 |
| 확인 창 글 | `words.js:227` `CONFIRM_TEXT`(`requeue_trip` `:243-246`은 Pode 안내), `state.js:394` 종류로 고름(`detached_partial` 꼴) | RL 창 글 셋 |
| [담기 재개] | `orchestrator.py:1025-1081` `_resume_fill`(RL `RECEIVED`는 `:1058-1059`에서 거절) | RL 갈래 |
| [강제 종료] | `on_trip_command` `:950-1023`, abort `:976-1023` | RL 갈래 |
| 비상정지 | `on_estop` `:774-797`, `estop_hold_robots` `:768-772`(`h.robot`이 있으면 확인 대기), 매니저 `_check_estop_holds` `manager.py:585-597`, `set_estop` `:465-492` | Task 3 |
| 매니저 틱 | `manager.py:705-735`(Pode 반복은 `everyone_here and running` 안) | RL 자리는 그 밖 |
| 노드 팔 클라이언트 | `fleet_manager_node.py:344-353`, `_send` `:1690-1706`, `_goal_response` `:1708`, `_goal_result` `:1727`, `GOAL_COMMANDS` `:165`, `_goal_blocked` `:1521-1535` | Task 4 |
| 팔 상태 · 신선도 | `_on_arm_state` `:535-552`(같은 `arm_ship` 키로 넣으면 교환 팔 상태를 덮고 `boot_id`로 재시작 오인), `mode_sync.py:9` `RECONNECT_GAP_S = 1.5` | `stand_state`는 따로 |
| 로봇 대상 명령 | `_create_admin_interfaces` `:442-470`, `_on_manual_ship` `:936-946`(`admin.local` 꼴) | `rl_basket_ready` |
| 브리지 명령 | `core/admin_commands.py:48-63` `COMMANDS`, `:79` `_NOT_TARGET`, `ros/command_sender.py:84-86`(contract 이름으로 클라이언트) | Task 5 |
| DB CHECK | `ck_admin_action_action` `design/db/order_db_extra.sql:50-61`(로봇 조치 `:55`), 최신 목록 `migrate/2026-12-16-c13-close.sql:13-24` | Task 5 |
| 화면 | `admin/state.js` `commandView` `:225-242`(arm_ship은 `[manual_ship]` 하나), `tripButtons` `:318`, FILLING_PAUSE 머리 `:909`(`words.js:340` `PAUSE_HEAD_TEXT.bench`), `rlTrip` `:912-914` | Task 5 |
| 재시작 | 브리지 `core/hello.py:94-150`(`FILLING` 등 진행 중 건 → `HELD(FLEET_RESTART)`, `RECEIVED`는 그대로), `recovery.on_recover` `:61-100`(→ `_detached` + `_revived`) | 바꾸지 않음. 보낼 때 `FILLING` 보고로 이 길에 들어감 |
| 가짜 팔(#103) | `sim/fake_robots/fake_robots/fake_arm_node.py` `stand_box_enabled`(기본 true, 바쁨 `NOT_READY`는 feedback 없이 `:262-306`, 실패도 `home_pending=true` `:52-60`, 락은 늘 참), `arm.stand_outcomes`(`scenario_cfg.py:90`) | Task 6 |
| 마감 · SHIP | 마감 뷰 `order_db_extra.sql:170-173`, SHIP 수량 조건 `reports.py:159-160` → `stock.py:260` | 바꾸지 않음(판단 6) |

---

### Task 0 (컨트롤러): 정할 것 · 브랜치 · 계획 커밋

- [x] 열린 것 2 · 6: 회신 문서 `reports/스프린트_8회차/회신_RL계획2_2026-12-23_사람용.md` · `_AI용.md`를 이 브랜치에 넣고, 미리 보내지 않고 PR 담당자 검토(박정욱 님 · 채희주 님)로 받는다(12-23 사용자 답).
- [ ] 브랜치 · worktree를 Global Constraints대로 만든다. `git merge origin/feat/rl-standbox-interface`(merge commit). `git log --oneline -3`과 `interfaces/fleet_interfaces/contract.yaml`의 `version: "1.11"`을 본다.
- [ ] 세우기 노드(`arm/arm_stand_box`, 채희주 님, #103 `node.py:331-360`)가 `request_id`를 형식 해석 없이 문자열 키로만 쓰는지 본다(`grep -n request_id`). 해석하면 멈추고 보고한다(계획 판단 7).
- [ ] 노드의 결과 콜백(`_goal_result` `:1727`)이 예외 때 추적 핸들을 지우는 줄을 찾아 둔다(Task 4의 결과 모름 갈래가 그 꼴을 따르지 않음).
- [ ] 위 "확인한 것" 표의 줄을 `grep -n`으로 다시 본다. 번호만 다르면 Task 0 아래에 적고, 뜻이 다르면 멈춘다.
- [ ] 이 계획을 새 브랜치에 넣고 훅 절차로 커밋: `docs(RL): 계획 2 — 주문 코어 RL 처리기 · [RL 바구니 준비]`.

**Task 0 확인 기록(2026-12-23, `da6e4bd0`):**
- 브랜치 `feat/rl-order-flow-2` = #97 `0a8ed279` + #103 `e5665e9e` merge commit `da6e4bd0`, contract `version: "1.11"`. worktree `/home/ane/dev_ws/roscamp-rl-flow2`.
- 세우기 노드는 `request_id`를 형식 해석 없이 문자열 키로만 쓴다(`arm/arm_stand_box/arm_stand_box/node.py:333-360`, 최근 32개 기억).
- 줄 번호: 표와 같음. 다른 곳만 적는다: `tripButtons`는 `state.js:313`, `on_reset`은 `orders/recovery.py:102`. 노드는 모드 전환 리셋 때도 `_fleet_boot_id`를 새로 만든다(`fleet_manager_node.py:685`).

### Task 1: 설정 · 명령 형

**Files:**
- Modify: `pc/fleet_core/fleet_core/common/params.py`(`OPTIONAL`, `FleetParams` 필드 둘)
- Modify: `pc/fleet_core/fleet_core/data/fleet_params.yaml`, `data/fleet_params_real.yaml`
- Modify: `pc/fleet_core/fleet_core/common/commands.py`(명령 둘 · 묶음 하나)
- Test: `pc/fleet_core/test/test_params_validate.py`, `pc/fleet_core/test/test_stand_commands.py`(새로)

**Interfaces:**
- Produces:
  - `FleetParams.stand_enabled: bool = False`, `FleetParams.stand_timeout_s: float = 360.0`(둘 다 `OPTIONAL`).
  - `@dataclass(frozen=True) StandCmd(trip_id: str, attempt: int, kind: str)` — 노드가 `StandBox`를 보냄.
  - `@dataclass(frozen=True) StandCancelCmd(trip_id: str, attempt: int)` — 노드가 그 goal을 취소.
  - `STAND_COMMANDS = (StandCmd, StandCancelCmd)`. 매니저 `_route`는 이 둘을 바깥(노드)으로 내보낸다(ARM_COMMANDS가 아님).

- [ ] **Step 1: 실패하는 시험**
  - `test_params_validate.py`: `load_params().stand_enabled is False`, `load_params().stand_timeout_s == 360.0`. yaml에 `stand_enabled: "yes"`(문자열)면 `check_types`가 거절, `stand_timeout_s: 0`이면 `check_measures`가 거절(`ZERO_MEANS_OFF`에 넣지 않음). `:37`의 `OPTIONAL` 완전 일치 목록에 두 키를 더한다(안 더하면 설정 추가만으로 기존 시험이 깨짐).
  - `test_stand_commands.py`: `StandCmd("T-1", 1, "box_blue")`가 frozen이고 `StandCmd in STAND_COMMANDS and StandCancelCmd in STAND_COMMANDS`, 둘 다 `ARM_COMMANDS`에 없음.
- [ ] **Step 2: 실패 확인** 주문 코어 시험 → `AttributeError: stand_enabled` · `ImportError: StandCmd`.
- [ ] **Step 3: 구현** 위 Interfaces. yaml 두 파일에 `stand_enabled: false  # RL 운영(설계 4-1). 켜는 동안 바꾸지 않음` · `stand_timeout_s: 360.0  # StandBox 결과 한도(RL-F7)`.
- [ ] **Step 4: 통과 확인** 주문 코어 시험 전체 통과, `test_record_head.py` · `test_params_real.py` 포함.
- [ ] **Step 5: 커밋** `feat(fleet): RL 운영 설정 · StandBox 명령 형 (RL 계획 2)`

### Task 2: `StandFlow` — 시작 조건 · 결과 대응 · 시간 한도

**Files:**
- Create: `pc/fleet_core/fleet_core/orders/stand.py`
- Test: `pc/fleet_core/test/test_stand_flow.py`

**Interfaces:**
- Consumes: Task 1 `FleetParams` · `StandCmd` · `StandCancelCmd`.
- Produces (`orders/stand.py`, ROS 없음, 시각은 인자로만):
  - `@dataclass(frozen=True) StandOutcome(trip_id: str, kind: str, reason: str = "", detail: str = "", arm_error: bool = False)` — `kind`는 `NOT_STARTED` · `SHIPPED` · `PAUSE` · `HOLD` · `ABORTED` 중 하나. `reason`은 운반 건 사유(`PICK_FAILED` · `RECOGNITION_ERROR` · `ARM_FAULT` · `ESTOP`) 또는 빈 값. `trip_id`는 결과 없이 끝난 경우에도 늘 채운다.
  - `judge_stand(success: bool, reason: str, box_at: str, cancel_why: str, timed_out: bool, phase: str) -> tuple[str, str, str]` — 순수 대응표(아래), `(kind, reason, detail)`.
  - `class StandFlow(params)`:
    - `set_ready(ready: bool) -> None`(S-3, 노드가 바뀔 때만 부름), `basket_ready() -> None`(S-5 참, S-6 풂), `clear_block() -> None`(S-6 풂, 그 RL 운반 건의 버튼이 부름)
    - `can_start(run_ok: bool, now: float) -> bool` — S-1 `stand_enabled`, S-2 `run_ok`, S-3 준비됨, S-5 바구니, S-6 막힘 없음, `job is None`, 시작하지 못함 재시도 대기(`arm_retry_wait_s`)가 지났음. S-7의 열린 RL 건은 코어가 후보를 고를 때 본다(Task 3)
    - `start(trip_id: str, kind: str, now: float) -> StandCmd` — attempt를 1 올리고(운반 건과 상관없이 늘기만) `job`을 둔다. `retry_trip`이 그 건이면 비운다
    - `on_feedback(trip_id, attempt, phase) -> None` — 이 job이면 마지막 `phase`만 적는다(시작 판정에 쓰지 않음). 다른 번호는 무시
    - `on_result(trip_id, attempt, success, reason, box_at, home_pending) -> StandOutcome | None` — 다른 번호면 `None`. `job`을 비우고 `judge_stand`로 판단. `SHIPPED`면 바구니를 거짓으로, `home_pending`이면 결과와 상관없이 S-6 막힘, `SHIPPED`+`home_pending`이면 `arm_error`. `NOT_STARTED`면 `retry_trip = trip_id`
    - `cancel(why: str) -> StandCancelCmd | None` — `why`는 `"ESTOP"` · `"ABORT"`. job이 없으면 `None`. 이미 취소한 job이면 새 명령 없이 `None`을 돌려주되, 새 `why`가 `"ESTOP"`이면 `cancel_why`를 `"ESTOP"`으로 올린다(비상정지가 앞섬). 처음 취소면 취소 시각을 둔다
    - `check(now: float) -> list` — 보낸 뒤 `stand_timeout_s`가 지나면 `cancel` 하고 `timed_out` 표시 → `StandCancelCmd`. 취소 뒤 `robot_timeout_settle_s`(시간 초과) · `arm_cancel_wait_s`(ESTOP · ABORT)가 지나도 결과가 없으면 job을 비우고 `StandOutcome`(그 `trip_id`)을 돌려준다(시간 초과 → `HOLD ARM_FAULT`, ESTOP → `HOLD ESTOP`, ABORT → `HOLD ARM_FAULT`, 셋 다 `detail` 앞에 `"no result"`)
    - `take_retry() -> str` — `retry_trip`을 비우고 그 값을 돌려준다(없으면 빈 값). 비상정지가 부름(Task 3)
    - `reset() -> None` — job · `retry_trip` · 바구니 · 막힘 · 재시도 수를 비운다. attempt는 그대로(모드 전환 리셋, Task 3)
    - 읽기: `job`(없으면 `None`, 있으면 `.trip_id` · `.attempt` · `.cancel_why`), `retry_trip`, `basket`, `blocked`
- **`judge_stand` 대응표(위에서 먼저 맞는 줄):**

| 조건 | 결과 |
|---|---|
| `success` | `SHIPPED` |
| `cancel_why == "ESTOP"` | `HOLD ESTOP` |
| `cancel_why == "ABORT"` | `ABORTED` |
| `timed_out` | `HOLD ARM_FAULT` |
| `reason == NO_RESULT` | `HOLD ARM_FAULT`(`detail` 앞에 `"no result"`) |
| `reason == NOT_READY` 이고 (`box_at != PLATE` 또는 `home_pending`) (v0.5) | `HOLD ARM_FAULT` |
| `reason in {NOT_READY, REJECTED}` | `NOT_STARTED` |
| `reason in {MODE_MISMATCH, LOCK_RELEASED}` and `box_at == PLATE` | `NOT_STARTED` |
| `box_at == GRIPPER` | `HOLD ARM_FAULT` |
| `reason == RECOGNITION_ERROR` | `PAUSE RECOGNITION_ERROR` |
| `reason in {STAND_FAILED, PICK_FAILED}` | `PAUSE PICK_FAILED` |
| 그 밖(`ARM_FAULT` · `UNKNOWN_TARGET` · `LOAD_MISS` · 상자가 작업대 밖인 `LOCK_RELEASED` · 뜻밖의 `CANCELED` 등) | `HOLD ARM_FAULT` |

  - 시작 여부는 결과 코드로만 가린다(feedback을 보지 않음). 실물 세우기 노드는 `DETECTING` feedback 뒤에도 HOME · 온도 검사로 `NOT_READY`를 낼 수 있다(#103 `episode.py:63-73,142-173`).
  - `REJECTED`는 노드가 goal을 보내지 못했거나 서버가 명시적으로 거절한 결과, `NO_RESULT`는 수락 뒤 결과를 잃은 경우다(Task 4). 둘은 노드가 정하는 내부 이름이고 운반 건 사유로 나가지 않는다.
  - 재시도 수에는 `NOT_READY`만 센다(RL-F4). 같은 건에 `NOT_READY`가 `move_retry_limit`번을 넘게 이어지면 `HOLD ARM_FAULT`(`detail` `"not ready {n} times"`). 다른 결과가 오면 0으로.

- [ ] **Step 1: 실패하는 시험** (`test_stand_flow.py`, 시각은 숫자)
  - `test_judge_table`: 위 표의 줄마다 한 사례(`parametrize`), `detail == f"{reason} phase={phase} box_at={box_at}"`(성공 · 시작 못 함은 빈 값). `DETECTING` feedback 뒤 `NOT_READY`도 `NOT_STARTED`(회귀 시험).
  - `test_start_conditions`: 기본(설정 꺼짐)이면 `can_start(True, 0)`가 거짓. 설정을 켜고 `set_ready(True)` · `basket_ready()` 뒤 참. 하나씩 빼면(준비됨 거짓 · 바구니 거짓 · `run_ok` 거짓 · job 있음 · 막힘) 거짓.
  - `test_one_box_per_basket`(Review Focus 1): 시작 → 성공 → `basket is False`, `can_start`가 거짓. `basket_ready()` 뒤 참.
  - `test_home_pending_blocks_until_button`: 성공 + `home_pending` → `arm_error`, `blocked`. `basket_ready()`나 `clear_block()` 뒤 풂. 실패(`STAND_FAILED` · `PICK_FAILED` · `LOAD_MISS` · `GRIPPER`) + `home_pending`도 `blocked`이고 `arm_error`는 거짓.
  - `test_attempt_and_stale_result`: 두 번째 `start`는 (다른 운반 건이어도) attempt 2. attempt 1 결과는 `None`이고 job을 건드리지 않음. `reset()` 뒤 `start`는 attempt 3.
  - `test_not_ready_does_not_cancel`(Review Focus 5): 보낸 뒤 `set_ready(False)`가 와도 `check`가 취소를 내지 않음(시간 한도 전).
  - `test_not_started_retry_wait_and_limit`: `NOT_READY` 뒤 `retry_trip`이 그 건, `arm_retry_wait_s` 전에는 `can_start` 거짓, 뒤에는 참. `move_retry_limit + 1`번째 `NOT_READY`는 `HOLD ARM_FAULT`. `MODE_MISMATCH`(PLATE) · `REJECTED`는 수에 들지 않음.
  - `test_no_result_holds`(Review Focus 6): `NO_RESULT` → `HOLD ARM_FAULT`, `detail`이 `"no result"`로 시작, `retry_trip`은 빈 값.
  - `test_timeout_then_give_up`: `stand_timeout_s` 지나 `check` → `StandCancelCmd` 하나. 그 뒤 결과가 오면 `HOLD ARM_FAULT`(성공이면 `SHIPPED`). 결과 없이 `robot_timeout_settle_s` 더 지나면 `check`가 `HOLD ARM_FAULT`(`"no result"`)를 돌려주고 job이 빔.
  - `test_cancel_estop_and_abort`: `cancel("ESTOP")` 뒤 실패 결과 → `HOLD ESTOP`, 성공 → `SHIPPED`. `cancel("ABORT")` 뒤 실패 → `ABORTED`. job 없으면 `cancel`은 `None`.
  - `test_estop_overrides_abort`: `cancel("ABORT")` → 명령 하나, 이어서 `cancel("ESTOP")` → `None`이고 `job.cancel_why == "ESTOP"`, 실패 결과 → `HOLD ESTOP`. 반대 순서(`ESTOP` 뒤 `ABORT`)는 `None`이고 `cancel_why`는 `ESTOP` 그대로.
  - `test_take_retry`: `NOT_READY` 뒤 `take_retry()`가 그 건을 돌려주고 `retry_trip`이 빈 값, 두 번째는 빈 값.
  - `test_give_up_keeps_trip_id`: 결과 없이 끝난 `check`의 `StandOutcome.trip_id`가 보낸 건.
- [ ] **Step 2: 실패 확인** → `ModuleNotFoundError: fleet_core.orders.stand`.
- [ ] **Step 3: 구현** 위 Interfaces. 사유 이름은 문자열 상수로 이 파일 위에 둔다(`fleet_interfaces`를 가져오지 않음). 사유 코드 이름(`PICK_FAILED` 등)은 `common/commands.py`의 기존 상수가 있으면 그것을 쓴다.
- [ ] **Step 4: 통과 확인** 새 시험 `-v` 전부 통과, 주문 코어 시험 전체 통과.
- [ ] **Step 5: 커밋** `feat(fleet): StandFlow — RL 시작 조건 · 결과 대응 · 시간 한도 (RL 계획 2)`

### Task 3: 주문 코어 · 매니저에 RL 자리

**Files:**
- Modify: `pc/fleet_core/fleet_core/orders/orchestrator.py`(사용자 담당)
- Modify: `pc/fleet_core/fleet_core/orders/recovery.py`(`_like_revived`에 `arm_ship` 보류, 되돌림 뒤 S-6 풂)
- Modify: `pc/fleet_core/fleet_core/manager.py`, `manager_route.py`(입력 넷 · 틱 자리 · `STAND_COMMANDS` 경로)
- Test: `pc/fleet_core/test/test_orders_stand.py`(새로), `pc/fleet_core/test/test_manager_stand.py`(새로)

**Interfaces:**
- Consumes: Task 2 `StandFlow` · `StandOutcome`.
- Produces:
  - `OrderOrchestrator.step_stand(now: float) -> None` — `StandFlow.check(now)`의 결과를 처리하고, `can_start`면 후보 하나에 `start`. 출력은 `self._out`.
  - `OrderOrchestrator.on_stand_ready(ready: bool)`, `on_stand_feedback(trip_id, attempt, phase)`, `on_stand_result(trip_id, attempt, success, reason, box_at, home_pending)`, `on_rl_basket_ready() -> tuple[bool, str, str]`(늘 받음: `(True, "", "")`)
  - `OrderOrchestrator.stand_busy() -> bool` — `StandFlow.job`이 있으면 참(조회).
  - `FleetManager`의 같은 이름 넷(`_input`으로 기록 · 재생, 그다음 `_pump`). `tick()`은 `self.arm.check_timeouts(now)` 다음에 `self.orchestrator.step_stand(now)` → `_pump()`(Pode 반복 밖). `switch_waits()`는 `stand_busy()`면 `"stand box job running"`을 돌려준다. `on_reset`은 `StandFlow.reset()`과 멈춘 RL 건 목록 비우기를 더한다.
- **규칙:**
  - **후보:** `StandFlow.retry_trip`이 있으면 그 건(주문판에 남아 있을 때). 없으면 주문판(`self._board`) 차례대로, 품목이 모두 `stand_kinds`이고 `_final` · `_holds` · `_detached` · `_parked` · 멈춘 RL 건에 없고 어느 Pode에도 묶이지 않은 건. 복구 목록(`on_recover`)에서는 고르지 않는다: 브리지 주문판이 같은 주문의 일반 건이 끝나기 전 RL 건을 빼므로(#97) RL-F2의 복구 조건이 지켜진다.
  - **`run_ok`:** 운행 `RUN` · `service_paused` 아님 · `_estop_block` 아님 · 배정 닫힘(`_gate`) 없음.
  - **S-7(계획 판단 3, 사용자 확정):** 멈춘 RL 건이 있거나 `_detached`에 robot `"arm_ship"`인 보류가 있으면 `retry_trip` 아닌 새 후보를 고르지 않는다.
  - **보고:**
    - 보내기 → 같은 묶음에서 `ReportTripCmd(trip, "arm_ship", TRIP_FILLING, {}, {})`를 먼저, 그다음 `StandCmd`. 같은 건을 다시 보낼 때(`retry_trip` · [담기 재개])도 낸다(브리지가 같은 상태는 받음, 보고 큐가 합침). `ASSIGNED`는 내지 않는다.
    - `SHIPPED` → `ReportOrderCmd(trip, "arm_ship", SHIPPED, dict(items), {}, "")`, `_final`에 넣고 `shipped += 1`. `arm_error`면 `EventOut("ERROR", "ARM_ERROR", "stand box ended outside HOME", "arm_ship", trip)`.
    - `PAUSE` → `ReportTripCmd(trip, "arm_ship", TRIP_FILLING_PAUSE, {}, {}, reason)` + `EventOut("WARN", "FILL_PAUSED", detail, "arm_ship", trip)`. 그 건을 멈춘 RL 건 목록에 둔다.
    - `HOLD` → `_detached[trip] = _DetachedHold("arm_ship", reason, dict(items), {}, {})` + `ReportOrderCmd(trip, "arm_ship", HELD, {}, dict(items), detail, reason)`. `ARM_FAULT`면(결과 모름 포함) `EventOut("ERROR", "FILL_FAILED", detail, "arm_ship", trip)`.
    - `ABORTED` → `ReportOrderCmd(trip, "arm_ship", CANCELED, {}, dict(items), detail, end_reason=OPERATOR_ABORT)`, `_final`에 넣음.
    - `NOT_STARTED` → 보고 없음(DB는 `FILLING` 그대로, `retry_trip`으로 다시 보냄).
  - **RL 보류 유지:** `recovery._like_revived`가 robot `"arm_ship"`인 떨어진 보류도 참을 돌려준다. 그래서 `_detached_applied`는 `APPLIED` · `DUPLICATE`일 때만 풀고(`LATE_REPORT` · 빈 값이면 보류를 두고 다시 누를 수 있음), `on_order_board` 정리도 지우지 않는다. `has_revived_hold(robot)`는 Pode 이름으로만 불리므로 바뀌지 않는다. docstring의 "쓰는 곳 셋"에 까닭을 적는다.
  - **[담기 재개] · [보충 불가]**(`_resume_fill`, 갈래 맨 앞): 멈춘 RL 건이면 `_check_mark` 뒤 `clear_block()`. `mark`가 비면 멈춘 목록에서 빼고 `retry_trip`으로 정해 다음 `step_stand`가 같은 건을 보냄 → `(True, "", "")`. `mark`로 남은 것이 0이면 `ReportOrderCmd(trip, "arm_ship", CANCELED, {}, missing, "nothing could be placed, missing {...}")` · `_final` · 멈춘 목록에서 뺌. `retry_trip`(시작하지 못해 기다리는 건)은 멈춘 건이 아니므로 기존 거절.
  - **[접수됨으로 되돌림]:** 기존 `_detached_command` 그대로(담은 수 0 → `RECEIVED`). RL 보류(robot `"arm_ship"`)를 받았으면 `clear_block()`. 보류는 답이 승인될 때까지 남는다(위 유지 규칙).
  - **[강제 종료]**(`on_trip_command` abort 갈래 맨 앞): 그 건이 지금 job이면 `cancel("ABORT")`. 명령이 나오면 받고, `None`이고 `cancel_why == "ESTOP"`이면 `(False, REJECT_ORDER_STATE, f"{trip_id}: emergency stop, waiting for the arm answer")`. 멈춘 RL 건이나 `retry_trip`이면 바로 `ABORTED` 보고(`retry_trip` · S-6 막힘 비움). RL `HELD`는 기존 규칙 그대로.
  - **비상정지:** `on_estop`에서 `cancel("ESTOP")`. 그리고 `take_retry()`가 건을 돌려주면(DB가 이미 `FILLING`인 진행 중 건, 판단 11) 그 건을 `HOLD ESTOP`으로 처리한다(`detail` `"estop while waiting to resend"`, `_detached` + `HELD(ESTOP)` 보고, 알림 없음). 멈춘 RL 건(`FILLING_PAUSE`)은 버튼 없이는 움직이지 않으므로 그대로 둔다. `estop_hold_robots`는 `self._robots`에 있는 로봇만 돌려준다(Review Focus 3).
  - **재시작:** `StandFlow`는 새로 만들어지므로 바구니는 "모름"(거짓). `on_recover`는 바꾸지 않는다. 보낸 건은 DB가 `FILLING`이라 Hello가 `HELD(FLEET_RESTART)`로 바꿔 `_detached`로 온다.
  - **주문판에서 사라진 건(v0.4 판단 12):** `on_order_board` 정리는 멈춘 RL 건 목록과 `retry_trip`을 지우지 않는다(`_detached` · `_parked`의 keep과 같은 까닭: 주문판이 늦거나 한 번 비어 와도 잊지 않음). 이 둘은 끝 보고 · 강제 종료 · 리셋으로만 비운다(`retry_trip`은 비상정지 때 `HELD(ESTOP)`로도 바뀜, 판단 11). 다시 들어온 멈춘 건은 새 후보가 아니고 S-7도 그대로다.

- [ ] **Step 1: 실패하는 시험** (`test_orders_stand.py`, `test_orders_dispatch.py`의 `make()` 꼴 + `stand_enabled=True` 설정, 시각은 `make`의 시계)
  - `test_rl_trip_sent_when_ready`: RL 건 하나 + 일반 건 하나. 준비됨 · 바구니 뒤 `step_stand` → 출력에 `StandCmd("T-5", 1, "box_blue")` 하나. 일반 건은 지금처럼 배차.
  - `test_filling_reported_before_send`(Review Focus 4): 같은 출력에서 `ReportTripCmd(... TRIP_FILLING ...)`가 `StandCmd`보다 앞, robot `"arm_ship"`.
  - `test_disabled_leaves_received`: 설정 꺼짐이면 `step_stand`가 아무것도 내지 않음.
  - `test_feedback_reports_nothing`: feedback 두 번 → 보고 없음.
  - `test_not_started_resends_same_trip`: `NOT_READY` → 보고 없음. 재시도 대기 뒤 `step_stand`가 같은 건 attempt 2(다른 RL 건이 앞에 있어도).
  - `test_shipped_report_and_final`: 성공 → `ReportOrderCmd(... SHIPPED, {"box_blue": 1}, {})`, `_final`에 있음, 다음 RL 건은 바구니 준비 전 안 보냄.
  - `test_pause_then_resume_fill`: `PICK_FAILED`(+`home_pending`) → `FILLING_PAUSE(PICK_FAILED)` + `FILL_PAUSED`, 막힘. `on_trip_command("resume_fill", trip, {})` → 받음, 막힘 풂, 다음 `step_stand`가 같은 건 attempt 2(다른 RL 건이 앞에 있어도).
  - `test_pause_then_mark_missing_cancels`: `mark {"box_blue": 1}` → `CANCELED` 보고, 막힘 풂, 다음 RL 건이 후보가 됨.
  - `test_open_rl_trip_blocks_next`(Review Focus 2): 첫 건 `FILLING_PAUSE`로 멈춤, 바구니 준비를 다시 받아도 두 번째 건을 보내지 않음. 첫 건이 `HELD`여도 같음.
  - `test_hold_goes_detached_and_requeue`: `ARM_FAULT` → `HELD(ARM_FAULT)` + `FILL_FAILED`, `_detached`에 robot `"arm_ship"`. `requeue_trip` → `RECEIVED` 보고(robot `""`). 답 승인 뒤 다시 후보.
  - `test_rl_hold_kept_until_applied`(Review Focus 7): `requeue_trip` 답이 `LATE_REPORT`면 보류가 남고 다음 RL 건을 보내지 않음, 다시 누를 수 있음. 주문판이 한 번 비어 와도 보류가 남음.
  - `test_no_result_alert_is_fill_failed`: 결과 모름(`NO_RESULT`, 시간 초과 뒤 포기) → `HELD(ARM_FAULT)` + `FILL_FAILED`, `ARM_NO_RESULT` 사건 없음.
  - `test_abort_running_and_paused`: job 중 abort → `StandCancelCmd`, 그 뒤 `CANCELED`(결과 `CANCELED`) 보고 `end_reason OPERATOR_ABORT`. 멈춘 건 · `retry_trip` abort → 바로 `CANCELED`.
  - `test_abort_rejected_during_estop_cancel`: 비상정지로 취소한 job에 abort → 거절, 결과 → `HELD(ESTOP)`. abort 뒤 비상정지 → 결과 `CANCELED`면 `HELD(ESTOP)`.
  - `test_estop_cancels_and_holds`: job 중 `on_estop` → `StandCancelCmd`. 결과 `CANCELED` → `HELD(ESTOP)`. 그동안 `step_stand`는 새로 보내지 않음.
  - `test_estop_holds_retry_trip`: `NOT_READY` 뒤 다시 보내기를 기다리는 건이 있을 때 `on_estop` → `HELD(ESTOP)` 보고 · `_detached`, 해제 뒤 `step_stand`가 그 건을 보내지 않음. 멈춘 RL 건은 `on_estop` 뒤에도 `FILLING_PAUSE` 그대로.
  - `test_estop_hold_not_basket_check`(Review Focus 3): RL `HELD(ESTOP)`가 있어도 `estop_hold_robots()`에 `"arm_ship"`이 없음.
  - `test_restart_hold_requeue`: `on_recover`로 RL 건이 `HELD(FLEET_RESTART)`(robot `"arm_ship"`)로 오면 `requeue_trip`을 받고, 바구니 준비 전에는 보내지 않음.
  - `test_restart_after_send`: 보낸 뒤(`FILLING` 보고 뒤) 관제가 다시 켜지면 그 건은 `on_recover`로 `HELD(FLEET_RESTART)`(robot `"arm_ship"`)로 오고 후보가 아님. 바구니가 "모름"이라 다른 RL 건도 보내지 않음.
  - `test_recover_list_not_candidates`: 복구 목록에 일반 건 + `RECEIVED` RL 건이 있고 주문판에는 일반 건만 있으면 RL 건을 보내지 않음. 주문판에 RL 건이 오면 보냄.
  - `test_mode_switch_waits_and_reset`: job이 있으면 `switch_waits()`가 빈 글이 아님. `reset_orders()` 뒤 job · `retry_trip` · 멈춘 목록이 비고, 리셋 전 attempt의 늦은 결과는 무시됨.
  - `test_manager_stand.py`: `FleetManager`(교통 포함 기존 꼴)에서 Pode가 다 오기 전(`everyone_here` 거짓)에도 `tick()`이 `StandCmd`를 냄. `StandCmd` · `StandCancelCmd`가 `tick()` 출력(바깥)으로 나옴. 비상정지 때 미발송 `StandCmd`가 지워지지 않음. 새 입력 넷이 기록되고, 기록을 `tools/replay.py`(`:113`) 꼴로 다시 돌린 출력이 처음 출력과 같음.
- [ ] **Step 2: 실패 확인** → `AttributeError: step_stand` 등.
- [ ] **Step 3: 구현** 위 규칙. RL 보고는 `_report_trip` · `_report_final`을 쓰지 않는다(Pode 기록이 없음). `_resume_fill` · abort의 기존 갈래와 거절 글은 바꾸지 않는다.
- [ ] **Step 4: 통과 확인** 주문 코어 시험 전체, 특히 기존 `test_orders_*` · `test_manager_*` · `test_trip_command.py`가 그대로 통과.
- [ ] **Step 5: 커밋** `feat(fleet): 주문 코어 RL 처리 — 보내기 · 보고 · 버튼 · 비상정지 (RL 계획 2)`

### Task 4: 노드 — `StandBox` 클라이언트 · `stand_state` · `rl_basket_ready`

**Files:**
- Modify: `pc/fleet_manager/fleet_manager/fleet_manager_node.py`(열린 것 2: 박정욱 님 영역)
- Modify: `pc/fleet_manager/fleet_manager/adapters.py`(`stand_goal` · `stand_result`)
- Modify: `pc/fleet_manager/test/node_bench.py`(가짜 `_stand` · `post_stand_state`, `FakeAction`(`:70`)이 feedback 콜백을 저장하고 부를 수 있게)
- Test: `pc/fleet_manager/test/test_node_stand.py`(새로, ROS)

**Interfaces:**
- Consumes: Task 1 `StandCmd` · `StandCancelCmd`, Task 3 매니저 입력 넷.
- Produces:
  - `adapters.stand_goal(cmd: StandCmd, boot_id: str) -> StandBox.Goal`(`request_id = f"{cmd.trip_id}#{boot_id}.{cmd.attempt}"`, `order_id = cmd.trip_id`, `kind = cmd.kind`)
  - `adapters.stand_result(result) -> tuple[bool, str, str, bool]`(`success, reason, box_at, home_pending`)
- **규칙:**
  - 클라이언트는 contract `stand_box`(arm `arm_ship`)로 하나 만든다(`callback_group` 은 fill · swap과 같은 것). 키는 `(trip_id, attempt)`.
  - `_dispatch`에 `StandCmd` · `StandCancelCmd` 갈래. `StandCmd`는 `GOAL_COMMANDS`에 넣어 `_goal_blocked`(비상정지)가 막는다.
  - **보내지 못함 · 명시적 거절:** 막히거나 `server_is_ready()`가 아니거나 goal 응답이 거절이면 `core.on_stand_result(trip, attempt, False, "REJECTED", "PLATE", False)`.
  - **결과 모름:** goal을 수락한 뒤 결과 future가 예외로 끝나면 핸들을 지우지 않고 그 핸들에 취소를 보낸 뒤(기존 `_goal_result`의 일반 팔 갈래처럼 바로 지우지 않음) `core.on_stand_result(trip, attempt, False, "NO_RESULT", "", False)`. 핸들은 취소 답이 오거나 `arm_cancel_wait_s`가 지나면 지운다.
  - feedback → `core.on_stand_feedback(trip, attempt, fb.phase)`. 결과 → `core.on_stand_result(trip, attempt, *adapters.stand_result(r))`. 취소는 기존 `self._goals.cancel` · 다시 보내기 꼴을 따른다.
  - `stand_state` 구독(contract `stand_state`, QoS `STATE`)은 `_arm_states` · `_mode_sync` · `_observe_lock`에 넣지 않고 `self._stand_state = (msg, 도착 시각)`에만 둔다. 노드 타이머(`_check_arms_lost`가 도는 곳)에서 `ready = 도착 후 1.5 s(RECONNECT_GAP_S) 안 and msg.state == IDLE and msg.lock and msg.mode == 시스템 모드`를 계산해 바뀔 때만 `core.on_stand_ready(ready)`. 거짓이 된 까닭(`stale` · `state=ERROR:{detail}` · `mode` · `lock`)은 노드 로그 한 줄. (v0.6에서 바뀜: RL 운영이면 같은 값으로 `_observe_lock(stand=True)` · `_sync_stand_lock`도 부른다. 이력 v0.6)
  - `rl_basket_ready` 서비스(contract 이름, `RobotCommand`)는 `_on_manual_ship` 꼴: `robot_id`가 `"arm_ship"`이 아니면 기존 대상 거절, 맞으면 `admin.local`로 한 번만 `core.on_rl_basket_ready()`.
  - `_finish_recovery`의 `arm_ship` WARN 로그는 그대로 둔다.
- [ ] **Step 1: 실패하는 시험** (`test_node_stand.py`, `node_bench.py` 꼴)
  - `test_stand_request_id_has_boot`(Review Focus 4): `StandCmd("T-5", 2, "box_blue")` → 보낸 goal의 `request_id == f"T-5#{boot_id}.2"`, `kind == "box_blue"`.
  - `test_stand_feedback_and_result_reach_core`: 가짜 서버가 저장된 feedback 콜백을 불러 feedback이 코어에 감, 결과도 그대로 감.
  - `test_stand_result_lost_after_accept`(Review Focus 6): 수락 뒤 feedback 없이 결과 future가 예외 → 그 핸들에 취소가 가고 코어에 `NO_RESULT`(`REJECTED`가 아님). 서버 거절은 `REJECTED`.
  - `test_stand_blocked_by_estop_reports_rejected`: 비상정지 중 `StandCmd` → goal 안 보냄, 코어에 `REJECTED`.
  - `test_stand_cancel_sent`: `StandCancelCmd` → 그 goal에 취소.
  - `test_stand_cancel_before_accept`: goal 응답 전에 `StandCancelCmd`가 오면, 수락되는 즉시 그 핸들에 취소가 감(비상정지의 유일한 멈춤 길, 설계 D-7). 거절되면 코어에 `REJECTED`.
  - `test_stand_ready_flags`(Review Focus 5): `IDLE`+락+모드 맞음 → 참 한 번. 같은 값이 계속 와도 코어 호출은 바뀔 때만. 거짓이 되는 넷(1.6 s 끊김 · `ERROR` · 락 풀림 · 모드 다름)은 `parametrize`로 각각 참인 상태에서 시작해 거짓 한 번.
  - `test_stand_state_not_in_arm_states`: `stand_state`가 와도 `/arm_ship/state` 처리(교환 팔 상태 · 재시작 판단)가 바뀌지 않음.
  - `test_rl_basket_ready_service`: `arm_ship` → 받음 · 코어 한 번(같은 `request_id` 두 번이어도 한 번). 다른 이름 → 거절.
- [ ] **Step 2: 실패 확인** (빌드 뒤 `colcon test`) → 시험이 실패.
- [ ] **Step 3: 구현** 위 규칙.
- [ ] **Step 4: 통과 확인** `colcon test --packages-select fleet_manager` 전체, 결과를 PR 본문용으로 적는다.
- [ ] **Step 5: 커밋** `feat(fleet): 노드 StandBox 클라이언트 · stand_state 준비 판정 · rl_basket_ready (RL 계획 2)`

### Task 5: 브리지 · DB · 화면 — [RL 바구니 준비]와 `arm_ship` 운반 건 화면

**Files:**
- Modify: `pc/service_bridge/service_bridge/core/admin_commands.py`(`COMMANDS` 한 줄, `_NOT_TARGET` 한 줄)
- Create: `design/db/migrate/2026-12-23-admin-action-rl-basket-ready.sql`
- Modify: `design/db/order_db_extra.sql:55`, `design/db/order_db.dbml`(머리 판), `design/db/README.md`, `design/CHANGELOG.md`, `docs/superpowers/specs/2026-11-18-order-db-design.md:340`
- Modify: `web/static/common/words.js`(`COMMAND_LABEL` · `CONFIRM_TEXT` · `PAUSE_HEAD_TEXT`), `web/static/admin/state.js`(`commandView` · `tripButtons` · 멈춤 머리)
- Modify: `docs/설계/인터페이스_명세.md`(3.1 · 3.3 "아직 구현 안 됨" 지움, 관리 명령 줄 목록, 4.4 `RobotCommand.srv` 주석, 판단 4 · 7에 맞춰 78행(2.1) · 804행(5장)의 "`ASSIGNED` → `StandBox` → `FILLING`"을 "`FILLING` 보고 → `StandBox`"로, 701행 `request_id`를 `trip_id#boot_id.attempt`로, 판 · 이력)
- Test: `pc/service_bridge/test/test_admin_commands.py`, `test_web.py`, `test_command_sender.py`(`FakeFleet`에 `/fleet/rl_basket_ready`), `design/db/tests/test_constraints.py`, `web/static/test/admin.test.js` · `words.test.js`

**Interfaces:**
- Produces:
  - `COMMANDS["rl_basket_ready"] = CommandSpec("RobotCommand", "robot_id", ("RL_BASKET_READY",), targets=frozenset({"arm_ship"}))`, `_NOT_TARGET[frozenset({"arm_ship"})] = "RL 바구니 준비 대상이 아님"`.
  - DB 동작 `RL_BASKET_READY`(로봇 조치 줄). 마이그레이션은 c13 목록 전체에 `RL_BASKET_READY`를 더해 `DROP CONSTRAINT IF EXISTS` 뒤 `ADD`(두 번 돌려도 됨), 순서 `rl-product` 뒤, 배포 DB → 브리지 → fleet. 주문 DB 판은 v1.6.
  - RL 운반 건 판별 `isRlTrip(t)`를 `state.js`에서 내보낸다(지금 `rlTrip` `:914` 식을 옮김). 버튼 · 카드 · 확인 창이 같은 함수를 쓴다.
  - 화면: `COMMAND_LABEL.rl_basket_ready = "RL 바구니 준비"`. `commandView`가 arm_ship 카드에 `[manual_ship, rl_basket_ready]` 차례로(기존 `buttons[0]` 시험 그대로). `CONFIRM_TEXT.rl_basket_ready`의 줄은 "팔이 멈춰 있고 주변을 비웠는지 봅니다" · "상자를 쥐고 있으면 빼서 작업대 시작 위치에 둡니다" · "팔이 HOME인지 확인한 뒤 바구니를 비우고 누릅니다", 확인 상자 "위 순서를 마쳤습니다".
  - `arm_ship` 운반 건(`isRlTrip`): FILLING_PAUSE 머리는 `PAUSE_HEAD_TEXT.rl = "담기 일시 중지 · RL 적재대"`. `HELD`면 `tripButtons`가 [접수됨으로 되돌림](`requeue_trip`)을 보인다(`holdButtons` · `hold_buttons_cases.json`은 건드리지 않음, 계획 판단 5).
  - RL 확인 창 글 셋(`detached_partial`처럼 명령 이름은 같고 창 글 종류만 다름, `state.js:394`가 RL 건이면 이 종류를 고름). 셋 다 둘째 줄은 `RL_RECOVER_LINE = "팔이 HOME 밖에 있으면 먼저 팔이 멈췄는지와 주변을 확인하고, 팔을 HOME으로 옮겨 확인합니다."`:
    - `rl_requeue_trip`: "이 운반 건을 접수됨으로 되돌립니다. RL 바구니가 준비되면 다시 싣습니다." · `RL_RECOVER_LINE` · "상자를 쥐고 있으면 빼서 작업대 시작 위치에 둡니다.", 확인 상자 "팔이 HOME에 있고 상자가 작업대 시작 위치에 있음을 확인했습니다".
    - `rl_resume_fill`: "같은 운반 건을 다시 싣습니다." · `RL_RECOVER_LINE` · "상자가 작업대 시작 위치에 있는지 확인합니다.", 확인 상자 위와 같음.
    - `rl_mark_missing`: "이 상품을 싣지 않고 운반 건을 취소합니다." · `RL_RECOVER_LINE` · "작업대 위 상자를 치웁니다.", 확인 상자 "팔이 HOME에 있고 작업대를 정리했음을 확인했습니다".
- [ ] **Step 1: 실패하는 시험**
  - `test_admin_commands.py`: manual_ship 꼴(`:176-205`)로 접수 · `pending_sends` · 다른 대상(`pode1`) 404 `UNKNOWN_ROBOT` 글 "RL 바구니 준비 대상이 아님" · 같은 키 재전송. `test_rl_basket_ready_registered`: `COMMANDS["rl_basket_ready"]`의 형 · 대상 · DB 동작을 직접 단언(`test_commands_and_arms_match_contract` `:162`는 등록된 것만 돌아 빠짐을 못 잡음).
  - `test_web.py`: `test_admin_command_errors`(`:642-688`) 표에 `rl_basket_ready` 대상 틀림 한 줄, 정상 POST 202.
  - `test_command_sender.py`: `FakeFleet`에 `/fleet/rl_basket_ready` 서비스, `test_fault_resolved_goes_to_its_own_service`(`:302-308`) 꼴로 그 서비스에 감.
  - `test_constraints.py`(`:361-415` 꼴): 옛 CHECK에서 `RL_BASKET_READY` INSERT가 `CheckViolation` → 마이그레이션 → 기존 줄 남음 · 새 값 OK · 두 번 돌려도 오류 없음.
  - `admin.test.js`: arm_ship 카드 버튼이 `["manual_ship", "rl_basket_ready"]`, RL `FILLING_PAUSE` 머리가 `"담기 일시 중지 · RL 적재대"`, RL `HELD(ARM_FAULT)` 버튼에 `requeue_trip`, 일반 `HELD(ARM_FAULT)`는 지금과 같음. RL 건의 [접수됨으로 되돌림] · [담기 재개] · [보충 불가] 확인 창이 `rl_*` 글이고 "바구니 확인 대기" 줄이 없음, 일반 건은 지금 글.
  - `words.test.js`: `COMMAND_LABEL.rl_basket_ready`, `rl_basket_ready` · `rl_*` 확인 창 글에 금지 말(`fleet` · `arm_ship` · `box_blue` · `HOME_PENDING` · `arm_home`) 없음.
- [ ] **Step 2: 실패 확인** 각 시험이 실패.
- [ ] **Step 3: 구현** 위 Interfaces. 명세는 3.1 · 3.3의 "아직 구현 안 됨"을 지우고, 관리 명령 줄 목록 · 404 설명에 `rl_basket_ready`, 4.4 주석에 `manual_ship · rl_basket_ready`. 판은 병합 직전 최신 `dev` · 열린 PR보다 뒤 번호(12-23 셈 v0.31).
- [ ] **Step 4: 통과 확인** 브리지 · 주문 DB · 화면 시험 전체, ROS 없는 수집, ruff.
- [ ] **Step 5: 커밋(둘로)** 코드 · 시험: `feat(bridge): [RL 바구니 준비] 명령 · arm_ship 운반 건 화면 (RL 계획 2)`. DB · 명세는 컨트롤러가 훅 절차로: `docs(db·명세): admin_action RL_BASKET_READY, 3.1 rl_basket_ready (RL 계획 2)`.

### Task 6: 가짜 시스템으로 끝까지 · 전체 시험

- [ ] **전체 시험:** Global Constraints의 시험 명령 전부. 새 시험은 `-v`로 따로 센다.
- [ ] **가짜 시스템(사용자에게 묻고, 다른 세션의 DB · ROS 도메인 확인 뒤):** 실제 브리지 · 시험 DB(시험 재고에 `box_blue` 입고)로 띄운다. `pc.launch.py`에 가짜 팔 `fake_stand_box:=true`, 주행 관제는 `stand_enabled: true`인 관제 설정 파일을 `params_file:=<파일>`로 준다(`stand_enabled:=true`는 launch 인자가 아님, #103 `pc.launch.py:75-89,182-205`). 시나리오 `arm.stand_outcomes`를 바꿔 가며 RL-F8 확인 목록을 본다.
  - 일반 운영(`stand_enabled: false`): 일반 주문 결과가 그대로, `box_blue` 운반 건은 `RECEIVED`로 남고 마감을 막지 않음.
  - RL 운영, 결과별: `ok`(→ `SHIPPED`, 다음 건은 [RL 바구니 준비] 뒤) · 바쁨 `NOT_READY`(→ 같은 건 다시 보냄) · `RECOGNITION_ERROR`(→ 일시 중지) · `STAND_FAILED` · `PICK_FAILED`(→ `FILLING_PAUSE(PICK_FAILED)` → [담기 재개]) · `LOAD_MISS` · 일반 `ARM_FAULT` · `UNKNOWN_TARGET` · `HELD_IN_GRIPPER`(→ `HELD(ARM_FAULT)` + 알림 → [접수됨으로 되돌림]) · `HOME_FAIL`(→ `SHIPPED` + 팔 알림, 버튼 전 막힘. 가짜 팔은 그 뒤에도 `IDLE`을 내므로 막힘은 코어가 지킴을 봄) · 비상정지(→ `HELD(ESTOP)`) · 관제 재시작(→ `HELD(FLEET_RESTART)` → 되돌림) · 시간 초과(`stand_timeout_s`를 짧게 둔 설정).
  - 가짜 팔이 낼 수 없는 것(락 풀림 · `stand_state` 끊김 · 결과 유실)은 노드 시험 대역(Task 4)으로 본 것을 표에 적는다.
  - 각 경우에 화면 · 스냅샷의 `arm_ship` 운반 건 표시, `SHIPPED` 뒤 마감 막힘 없음, SHIP 원장 1개를 따로 단언한다.
  - 결과를 PR 본문 초안에 표로 적는다. 하지 못한 것은 "미검증"과 까닭.
- [ ] **정리:** 띄운 프로세스를 그 PID로 끈다. PR 본문 초안(자동 시험 결과, ROS 시험 결과, 가짜 시스템 확인 표, 열린 것 답, #97 · #103 위에 있다는 것). push · PR은 사용자 요청 뒤.

## 설계 → Task 대응

| 설계 · 요청 | Task |
|---|---|
| K-1 · RL-F1 `StandBox` 클라이언트 · `stand_state` | 4 |
| K-2 · RL-F2 배차 제외 | #97(바꾸지 않음), 후보 고르기 3 |
| K-3 · RL-F3 시작 조건 S-1 ~ S-7 | 2(판단) · 3(`run_ok` · S-7 후보 고르기) · 4(S-3 신선도) |
| K-4 · RL-F4 결과 표 · 알림 | 2(`judge_stand`) · 3(보고 · 알림) |
| K-5 · RL-F5 버튼 · `rl_basket_ready` | 3 · 4 · 5 |
| K-6 · RL-F6 비상정지 | 3 · 4 |
| K-7 · RL-F7 시간 한도 · 설정 · 재시작 | 1 · 2 · 3 |
| RL-F8 시험 | 2 ~ 6 |
| B-3 [RL 바구니 준비] | 5 |
| B-4 확인(`arm_ship` 운반 건 화면 · 스냅샷 · 마감 · SHIP 원장) | 5(화면 글 · RL 확인 창), 6(가짜 시스템), 계획 판단 6 |
| B-3 복구 안내(RL 건 버튼 옆 같은 안내) | 5(RL 확인 창 글 셋) |

## 계획 판단

| 판단 | 까닭 |
|---|---|
| 1. 판단은 ROS 없는 `orders/stand.py` 한 곳, 노드는 이름 · 신선도 · 전달만 | 기존 팔 작업(`arm/jobs.py`)은 Pode마다 짜여 있어 Pode 없는 RL 건에 맞지 않는다. 주문 코어 시험이 ROS 없이 CI에서 돈다 |
| 2. `stand_state` 신선도는 노드가 판정하고, 코어에는 "준비됨"이 바뀔 때만 보낸다 | 코어는 기록 · 재생 때문에 바뀔 때만 입력을 받는다. 5 Hz 상태를 그대로 넣으면 기록이 부푼다. 1.5 s는 노드의 `RECONNECT_GAP_S` |
| 3. (사용자 확정 12-23) S-7 "진행 중인 RL 작업 없음"에 멈춘 RL 건(`FILLING_PAUSE`)과 RL 보류(`HELD`)도 넣는다 | 작업대 위 상자는 그 건의 것이라 다른 건이 집으면 기록이 어긋난다. 설계의 S-6(HOME 밖 팔)도 그 건의 버튼으로 풀리므로 같은 원칙이다. 새 장치 없이 "열린 RL 건이 있으면 기다림" 하나로 정한다 |
| 4. (사용자 확정 12-23, v0.1의 "첫 feedback 때 보고"를 바꿈) `StandCmd` 바로 앞에 `FILLING`을 보고하고, 시작 여부는 결과 코드로만 가린다. 시작하지 못함이면 DB를 `FILLING`으로 둔 채 같은 건을 다시 보낸다 | 실물 노드는 feedback 뒤에도 `NOT_READY`를 낼 수 있어 feedback이 시작의 증거가 아니다. 또 첫 보고 전에 관제가 꺼지면 DB가 `RECEIVED`라 다시 실행될 수 있다. 보낼 때 보고하면 재시작 때 Hello가 보류하므로 두 번 싣지 않는다. 확실하지 않을 때는 멈춰 두는 쪽이고, 실제로 시작하지 않은 건을 관리자가 한 번 되돌려야 할 수 있다. 브리지는 같은 상태 · `FILLING → FILLING_PAUSE · HELD · SHIPPED` · `FILLING_PAUSE → FILLING`을 받는다(`transitions.py:19-45`). v0.5: 단 `NOT_READY`는 `box_at == PLATE`이고 `home_pending` 거짓일 때만 시작 안 함(움직인 뒤의 `NOT_READY`는 `HOLD ARM_FAULT`, PR #106 채희주 님 · 사용자 확정) |
| 5. RL `HELD`의 [접수됨으로 되돌림] 버튼은 `tripButtons`에 RL 갈래로 넣고 `holdButtons` · 사례 파일은 건드리지 않는다 | 사례 파일은 파이썬 시험과 함께 쓰는 원본이다. RL 갈래는 화면만의 일이다 |
| 6. B-4 확인 중 마감 · 스냅샷 · SHIP 원장은 코드를 바꾸지 않는다 | 조사 결과 로봇 종류로 거르지 않고(`snapshot.py:131-137`, `order_db_extra.sql:170-182`), SHIP 원장은 `qty_placed > 0`만 본다(`reports.py:159-160`). 그래서 `SHIPPED` 보고에 `{"box_blue": 1}`을 꼭 싣는다(Task 3). 확인은 Task 6 |
| 7. (사용자 확정 12-23) `request_id`에 노드 `boot_id`를 넣는다. IR-20 UUID 표기 · #103 주석과 다른 예외로 적는다 | 관제를 다시 켜면 attempt가 1부터 다시 시작한다. 세우기 노드는 끝난 번호에 처음 결과를 돌려주므로 옛 실패가 되돌아올 수 있다 |
| 8. RL 보류는 `_like_revived`에 넣어 승인 답까지 유지한다 | 비상정지 보류와 같은 기존 규칙(R2-09)이라 새 장치가 없다. 답이 늦게 와 보류가 풀리면 S-7이 다음 건을 열어 작업대 상자가 어긋난다 |
| 9. RL 후보는 주문판에서만 고른다 | 브리지 주문판이 같은 주문 일반 건이 끝나기 전 RL 건을 빼므로(#97) 복구 뒤에도 RL-F2 순서가 지켜진다. 복구 목록은 지금처럼 전체를 받아 끝난 건 판단에 쓴다 |
| 10. 비상정지가 강제 종료보다 앞서고, 취소와 엇갈린 성공은 `SHIPPED` | 기존 Pode 갈래가 정지 판단 중 강제 종료를 거절한다. 실린 것은 실린 대로 기록한다 |
| 11. 비상정지 때 다시 보내기를 기다리던 RL 건(`retry_trip`)도 `HELD(ESTOP)` | DB가 이미 `FILLING`인 진행 중 건이다. "비상정지 순간 진행 중이던 건은 보류"라는 기존 원칙 그대로이고, 해제 뒤 팔이 사람 확인 없이 다시 움직이지 않는다 |
| 12. (사용자 확정 12-23, v0.4) 멈춘 RL 건 · `retry_trip`은 주문판 정리에서 남긴다 | v0.3은 주문판에서 빠지면 지웠다. 주문판이 한 번 비어 오면 S-7이 풀려, 다시 온 멈춘 건을 [담기 재개] 없이 보내거나 다른 RL 건이 작업대 위 앞 건의 상자를 집을 수 있다. 판단 8과 같은 원칙이고, central이 다른 길로 그 건을 닫으면 리셋까지 S-7이 막히는 대가도 같다 |
| 13. (v0.4) 강제 종료 뒤 결과를 모름(`NO_RESULT`)은 `HOLD ARM_FAULT`(비상정지 뒤는 `HOLD ESTOP`) | `check()`의 "강제 종료 뒤 결과가 없으면 팔 상태를 모름"과 같은 규칙을 결과 길에도 둔다. `CANCELED`로 닫으면 상자가 이미 바구니에 들어갔어도 다음 RL 건이 바로 실린다 |

## 열린 것 (사용자가 정함)

| 상황 | 제안 |
|---|---|
| 1. ~~보고 순서~~ **정함(12-23)** | 보낼 때 `FILLING`(계획 판단 4). `ASSIGNED`는 내지 않음 |
| 2. ~~노드 담당~~ **정함(12-23, 제안안)**. 박정욱 님 영역을 고친다: `fleet_manager_node.py` · `adapters.py`(Task 4), `manager.py` · `manager_route.py`(Task 3), `common/commands.py` · `common/params.py` · `data/fleet_params*.yaml`(Task 1) | RQ-F1 · F7 때처럼 사용자가 구현하고 박정욱 님이 PR 리뷰. 회신 문서로 Task 1 전에 알린다 |
| 3. ~~브랜치~~ **정함(12-23, 제안안)** | `feat/rl-order-flow`에서 새 브랜치, #103을 merge commit으로 합침, PR base는 #97 브랜치(Global Constraints) |
| 4. ~~빌드 링크~~ **정함(12-23)**: `~/iponic_ws`는 `roscamp-work` 시험 세션이 쓴다 | 별도 작업 공간 `~/rl2_ws`에 빌드한다(Global Constraints 시험 명령) |
| 6. 설계 6판과 fleet 요청서 문구가 이 계획과 다르다: `ASSIGNED` → `FILLING` 순서(설계 68행 · 347행, 요청서 58행), S-7 "진행 중인 RL 작업 없음"(설계 126행 · 164행), `request_id` = "trip_id + 시도 번호"(설계 191행, 요청서 67행, #103 `StandBox.action:7`, IR-20 `통신_규칙.md:56`, 인터페이스 명세 78 · 701 · 804행 — 명세는 Task 5에서 고침), `NOT_READY` 재시도 한도(설계 114행 "다시 보내기만" ↔ RL-F4 "재시도 횟수에 셈") | 결정은 끝남(판단 3 · 4 · 7). 회신 문서 한 장(사람용 · AI용)으로 박정욱 님 · 채희주 님에게 알리고 설계 문구는 7판에서 고쳐 달라고 요청한다. 채희주 님께는 `request_id`를 문자열 키로만 쓰는지 확인을 묻는다. S-7을 넓혀 멈춘 RL 건을 사람이 처리할 때까지 모든 RL 건이 기다린다는 점과, 보낼 때 `FILLING`이라 시작하지 못한 건도 재시작 뒤 보류로 온다는 점을 회신과 PR 본문에 적는다 |
| 5. 로드맵 8장(162행)이 아직 "#97은 계획 2와 함께 병합"이라고 적혀 있다. 12-22 fleet 거르기로 #97은 따로 병합할 수 있다 | 이 계획 밖. 로드맵을 고칠 때 함께 고친다 |

## Self-Review

- **설계 범위:** 8-3 K-1 ~ K-7, 8-4 B-3 · B-4, fleet 요청 RL-F1 ~ F8이 위 대응 표에 Task가 있다. 3장 결과 표의 모든 줄이 Task 2 `judge_stand` 표와 Task 3 보고 규칙에 있다(강제 종료 `CANCELED` → `ABORTED`, 비상정지 → `HOLD ESTOP`, 결과 모름 → `HOLD ARM_FAULT`).
- **설계와 다른 곳:** S-7을 넓게 읽음(판단 3), 보낼 때 `FILLING` · `ASSIGNED` 생략(판단 4), `request_id`에 `boot_id`(판단 7). 셋 다 사용자가 12-23에 정했고 새 장치 없이 기존 원칙으로 정했다.
- **이름 일치:** `StandCmd(trip_id, attempt, kind)` · `StandCancelCmd(trip_id, attempt)` · `StandFlow`(`retry_trip` · `reset`) · `StandOutcome(trip_id, kind, reason, detail, arm_error)` · `judge_stand` · `step_stand` · `stand_busy` · `on_stand_ready` · `on_stand_feedback` · `on_stand_result` · `on_rl_basket_ready` · 노드 내부 결과 `REJECTED` · `NO_RESULT` · 화면 `isRlTrip` · `rl_requeue_trip` · `rl_resume_fill` · `rl_mark_missing`가 Task 1 ~ 5에서 같다.
- **Review Focus:** 일곱 줄 모두 소유 Task에 시험 이름이 있다.
- **길이:** 코드 블록 없이 서명 · 규칙 · 시험 이름만 적었다.

## 계획 판 기록

| 판 | 날짜 | 내용 |
|---|---|---|
| v0.6 | 2026-12-23 | G-3: 채희주 님 `feat/fleet-rl-lock`(`8130bf8`, RL 운영 `arm_ship` 락을 `stand_state`로, A-12)을 #106에 합침(merge commit로 원래 커밋 보존). 같은 이름 메서드가 둘 생기는 것을 맞춤: `stand_state` 구독 · `_post_stand_state` · `_on_stand_state`는 Task 4의 하나, 값은 `_stand_state` 한 곳, `_on_stand_state`가 RL 운영이면 락 처리를 이어 부름. RL 운영 여부는 `FleetParams.stand_enabled`(노드 매개변수 지움). 락 시험은 설정 파일로 RL 운영을 켜고, 일반 운영에서 `stand_state`가 풀림을 보여도 락이 그대로인지 확인을 더함. 잠금 확정 뒤 풀림 표시를 보는 4곳은 결과 보고 뒤에 표시가 바뀌므로 잠깐 기다림(가끔 실패하던 것). 코드는 머지 커밋 `912b3005`에 |
| v0.5 | 2026-12-23 | PR #106 채희주 님 검토(세우기 노드가 시작 자세로 움직인 뒤 온도 검사로 `NOT_READY` · `box_at UNKNOWN` · `home_pending true`를 낼 수 있음) 반영, 사용자 확정: `NOT_READY`는 `box_at == PLATE`이고 `home_pending` 거짓일 때만 다시 보냄, 그 밖은 `HOLD ARM_FAULT`(판단 4). `judge_stand`에 `home_pending` 인자. 노드 쪽 `moved` 기준 수정은 채희주 님. 같은 회신에서 정함: `feat/fleet-rl-lock`을 #106에 합침(브랜치가 원격에 올라온 뒤), G-2 지금대로 · G-6 뒤로 · G-7 계획 2 병합 전까지 `box_blue` 재고 0 |
| v0.4 | 2026-12-23 | 브랜치 전체 검토 반영: 판단 12(멈춘 RL 건 · `retry_trip`은 주문판 정리에서 남김, 사용자 확정) · 판단 13(강제 종료 뒤 결과 모름은 `HOLD ARM_FAULT`), Task 3 "주문판에서 사라진 건" 문장 바꿈. 코드 `fb100110` |
| v0.3 | 2026-12-23 | 사용자 답 반영(판단 11 보류, 열린 것 2 사용자 구현 · 박정욱 님 리뷰, 회신은 PR 검토로, 노드 빌드는 `~/rl2_ws`). decision-scout 지적 반영: 비상정지 때 `retry_trip`도 `HELD(ESTOP)`(판단 11, `take_retry`, 시험 둘), 노드 수락 전 취소 시험, 인터페이스 명세 78 · 701 · 804행을 Task 5에서 고침, 열린 것 2를 제안안으로 정하고 박정욱 님 영역 파일 목록을 넓힘, 열린 것 6에 명세 · 설계 114행 |
| v0.2 | 2026-12-23 | codex 검토(높음 4 · 중간 6 · 낮음 2) 반영, 사용자가 제안안 승인. 보낼 때 `FILLING`(판단 4 바꿈) · 결과 코드로만 시작 판정 · `NOT_READY`만 재시도 수 · `REJECTED`와 `NO_RESULT` 구분 · 알림은 `FILL_FAILED` · RL 보류는 `_like_revived`로 승인까지 유지 · `switch_waits` · `reset` · 후보는 주문판에서만 · 모든 `home_pending`에 S-6 · 버튼 뒤 풂과 같은 건 우선 · 비상정지가 강제 종료보다 앞섬 · RL 확인 창 글 셋 · Task 6 명령과 경우 · 시험 보완(`OPTIONAL` 목록, 등록 단언, `FakeAction` feedback, 재생 출력 일치) · 줄 번호 고침. 판단 8 ~ 10 더함 |
| v0.1 | 2026-12-23 | 처음 씀. decision-scout 검토 반영(첫 feedback 전 재시작 시험, `request_id` 해석 확인, 설계 · 요청서 문구 어긋남을 열린 것 6으로). 기준 `feat/rl-order-flow` `0a8ed279` + #103 `e5665e9e`. 조사 요지는 세션 메모(fleet · 브리지 두 갈래) |
