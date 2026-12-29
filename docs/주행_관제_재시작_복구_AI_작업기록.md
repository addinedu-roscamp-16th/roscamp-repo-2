# 주행 관제(fleet) 재시작 복구 — AI 작업 기록 (C-01)

- **판:** v0.9 (2026-12-16)
- **기준 브랜치:** 팀 `dev` `2f6731b`(12-14). 아래 사실은 v0.7까지 `test/it-1212` `7dccda4` = 팀 `dev` `d5016dd` + ② · ③ · ⑤ + ④의 코드에서 읽었습니다. 병합된 `dev`의 코드는 `test/it-1212` `9f1def6`에서 버튼 이음매 시험 `pc/fleet_core/test/test_hold_buttons_seam.py`만 뺀 것과 같습니다(`git diff 9f1def6 2f6731b -- pc interfaces`, 7장). `7dccda4` 뒤 12-11 보완(2-7)이 들어 있습니다.
- **병합(12-14, 모두 merge commit):** ① #62 → `dev` `d5016dd`(12-10). ⑤ #65 → ③ 브랜치 `d9543e4`, ③ #64 → ② 브랜치 `fc712ae`, ② #63 → `dev` `c278e7f`, ④ #66 → `dev` `2f6731b`(충돌 풀이 `a5fcdfb`: 문서는 판이 겹쳐 ④ 쪽 이력 줄을 뒤 번호로(설계 검토 사항 v1.22 · 명세 v0.20), 코드는 `convert.py` · `words.js` · `words.test.js` · `test_convert.py` · 브리지 README). 기준을 `dev`로 옮기지 않고 쌓인 채 합쳤습니다. 설계 · 계획 문서도 모두 `dev`에서 엽니다.
- **fleet 개발 요청 16판**(F-26 ~ F-40)은 ② `cdea795`에서 커밋했고 #63으로 `dev`에 들어갔습니다.
- **묶음 이름 대응:** 계획 · 커밋 · 코드 주석 · README의 "PR 1 ~ 4"는 ② = PR 1, ④ = PR 2, ③ = PR 3, ⑤ = PR 4입니다(순서가 엇갈림).
- **사람용 안내:** [주행_관제_재시작_복구_안내.md](주행_관제_재시작_복구_안내.md) (그림 · 관리자 화면 · 4차 시험 점검표)
- **읽는 이:** 이 작업을 이어받거나 C-01 PR을 검토할 AI 에이전트
- **규칙:**
  - 설계와 코드가 다르면 코드가 맞습니다. 다른 곳은 5장에 모았습니다. 확인하지 못한 것은 6장에 "확인 못 함"으로 적었습니다.
  - 줄 번호는 바뀌므로 파일 · 함수 이름으로 적습니다.
  - 미확정 항목(`Q-nn` "열림")에 걸리면 짐작해 구현하지 말고 사용자에게 묻습니다(저장소 `CLAUDE.md`).
  - fleet 파일(`fleet_manager_node.py` · `adapters.py` · `manager.py` · 교통 층 · `arm/jobs.py`)을 고치면 박정욱 님 PR 리뷰가 필요합니다.

## 0. 번호 풀이

| 번호 | 뜻 | 원본 |
|---|---|---|
| C-01 | fleet 재시작 복구(① ~ ⑤). C-02 고장 입력(격리), C-09a fleet 사건 알림(`ReportEvent`), C-15 모드 전환 절차(브리지 · central) | `reports/스프린트_6회차/주문-운영-로드맵.md` |
| RQ-F1 · RQ-F7 | fleet 담당에게 낸 요청: 재시작 복구 · 모드 전환 리셋 | fleet 개발 요청(15판 · 16판) 3장 |
| F-1 · F-10 · F-11 · F-13 · F-14 · F-18 · F-20 | **정함.** 12-09 회신으로 정한 것: 판정용 주문판 · 배정 열림 입력 · 세대 불일치 처리 · 모드 전환 신호 · 재시작 보류 상태별 · 바구니 확인 대기 · 이번 전환의 central 순환 | 요청 문서 5-2 (15판에도 있음) |
| F-26 ~ F-33 | **제안(16판 5-1 "토의할 것").** [다시 투입] 두 길(F-26) · 교통 결과 확인(F-27) · 새 입력 넷(F-28) · 닫히면 WORK 호출 거둠(F-29) · 리셋 때 FILLING → 쉼(F-30) · 대기열 멈춤 뒤 이어 하기(F-31) · 사건 `source`(F-32) · 대역 옵션(F-33). ② ③ ⑤ PR 리뷰에서 박정욱 님께 확인받을 것이고, 정한 근거로 쓰지 않습니다. 단 F-32는 사용자 결정 12-11로 정함 | 16판 5-1 |
| F-34 · F-35 | **정함(16판 5-2).** `BASKET_CHECK`는 `fault_reason`으로(F-34) · 복구 중 거절 규칙(F-35) | 16판 5-2 |
| F-36 ~ F-40 | **F-37은 고침(③ `258400e`, 리뷰 요청), 나머지는 시험 뒤 토의(16판 5-1).** 재시작하면 치움 · 격리 · 락 표시가 사라짐(F-36) · 복구 중 Pode가 대기 자리로 떠남(F-37) · 지도에 못 오른 Pode가 fleet 전체를 멈춤(F-38) · 모드 전환 리셋 뒤 도크 붙잡기(F-39) · 그 밖 낮음(F-40) | 16판 5-1, 2-7 |
| Q-04 · Q-17 · Q-29 | 재시작 보류 버튼 기준(결정) · 복구 중 명령은 `NOT_READY`(결정) · 끝 보고 `LATE_REPORT` 정리(열림) | `docs/설계/설계_검토_사항.md` |
| "Ruling F9 · F11 · F12 · M1 · M2 · R5" | 코드 주석에 남은 구현 중 판단 번호. 저장소 문서에서 정의를 찾지 못함(6장) | — |

fleet 개발 요청 16판(12-14 17판에서 병합 상태 반영) 경로: `dev`의 `reports/스프린트_6회차/개발요청_fleet_시험모드_재시작복구_2026-12-07_{사람용,AI용}.md`(12-14 #63 병합 전에는 15판).

## 1. 전체 구조와 불변 조건

### 1-1. 상태를 쥔 곳

| 상태 | 자리 | 쓰는 단계 |
|---|---|---|
| 배정 닫힘 이유 `_gate` (`mode` · `recovery` · `mode_switch`) | 노드 `fleet_manager_node.py`. `core.set_dispatch_gate`로 교통 층(`set_dispatch_open`)과 주문 코어(`on_dispatch_gate`) 둘에 같은 값 | ② · ③ · ⑤ |
| 목록 부르기 `ListCaller` | `fleet_manager/open_trips.py` (ROS 없음) | ③ · ⑤ |
| 모드 전환 판단 `ModeSwitch` | `fleet_manager/mode_switch.py` (ROS 없음) | ⑤ |
| 보고 대기열 `ReportQueue.idle` · `restart` · `take_applied` | `fleet_manager/report_queue.py` | ② · ⑤ |
| 떨어진 보류 `_detached`(`_DetachedHold`) · 되살림 표시 `_revived` | `fleet_core/orders/recovery.py` `OrderRecovery`(믹스인) + `orchestrator.py` | ② |
| 바구니 확인 대기 `basket_check` | 교통 층 `traffic/zone/robots.py`(칸) · `calls.py`(`eligible`에서 뺌) · `health.py`(`basket_check_refusal`) · `views.py`(`fault_reason`) | ③ |
| 보류 직전 상태 `held_from` · 되살림 `revived` | DB 함수 `trip_event_data`(`design/db/order_db_extra.sql`, 마이그레이션 `2026-12-10-c01-trip-hold-view.sql`) | ④ |
| 떨어진 보류 버튼 표 | 브리지 `core/hold_buttons.py` · 웹 `admin/state.js` `holdButtons` (사례 파일 `web/static/test/hold_buttons_cases.json` 공유) | ④ |

### 1-2. 전역 불변 조건 (리뷰 때 먼저 볼 것)

1. **배정은 되살리기 뒤에만 열린다.** `_finish_recovery`는 `recover_trips` → `set_basket_check` → `_gate.discard(GATE_RECOVERY)` 순서를 한 콜백에서 한다. 주문 코어가 되살리기를 거절하면 `recovery`를 지우지 않는다.
2. **주문 코어에 닿는 새 입력은 모두 `FleetManager`의 `_input`으로 기록 · 재생된다**(`set_dispatch_gate` · `recover_trips` · `reset_orders` · `set_basket_check` · `reinstate`). 노드가 `core.orchestrator` · `core.traffic`을 직접 바꾸지 않는다. `BasketChecked`는 따로 기록하지 않고 기록되는 `reinstate` 안에서 `orchestrator.on_basket_checked`를 부른다(재생 때 두 번 들어가지 않게).
3. **되살린 보류는 어느 Pode 기록(`rec.order`)에도 묶이지 않는다.** `_waiting_orders`는 `_holds` · `_detached` · `_parked` · `_final`을 뺀다. `on_order_board`의 정리는 `_revived`를 지우지 않는다.
4. **떨어진 보류의 버튼은 보고만 낸다**(`_detached_command`): `_finish_fill` · `_start_outbound` · `ArmResetCmd` · `ReleaseCmd` · `DispatchCmd`를 내지 않는다.
5. **복구 · 모드 전환 중 관리자 버튼은 `NOT_READY`**(`_recovering()` = `_gate & {recovery, mode_switch}`): `on_force_ship` · `on_trip_command` · `on_manual_ship`.
6. **contract 칸 · 타입은 바뀌지 않는다.** 1.8(`BASKET_CHECK`, ①) · 1.9(⑤, 주석과 코드 목록) 모두 이름 · 주석만.
7. **fleet은 자동 `Hello`를 하지 않는다**(F-11). 새 `Hello`는 켜질 때와 모드 전환 리셋 때(`ReportQueue.restart`)뿐이다.
8. **`RECOVERY_WAIT` 로그는 사건(`EventOut`)으로 내지 않는다.** 사람이 손대야 풀리는 두 경우만 `RECOVERY_BLOCKED`(ERROR) 사건을 복구 라운드마다 한 번 낸다.

## 2. 단계별 기록

### 2-1. ① 브리지 (`dev` 병합, PR #62 `d5016dd`, TT-98)

- **목적:** fleet이 새 세대 번호로 끝나지 않은 건 목록을 받게 하고, 재시작 때 DB 진행 건을 상태별로 정리하고, 옛 세대 보고를 막는다.
- **근거:** `docs/superpowers/specs/2026-12-10-sprint6-c01-bridge-design.md` 2판. F-14 ①(배정됨 → 접수됨), 재배정 대기 유지, F-11, SB-01 세대 막기(12-10 사용자), Q-04 · Q-17 결정.
- **파일 · 함수:**
  - `pc/service_bridge/service_bridge/core/board_trips.py` `list_open_trips`(세션 `epoch`를 `FOR SHARE`로 읽고 다르면 `INVALID_REQUEST`) · `_read`(central용 `list_board_trips`와 같은 조회)
  - `core/hello.py` `_hold_active`(ASSIGNED → RECEIVED · 로봇 비움, FILLING · 로봇 있는 FILLING_PAUSE · TRANSPORTING → HELD(`FLEET_RESTART`), 로봇 없는 FILLING_PAUSE 그대로, 바꾼 건의 보고 번호 `(epoch, 0)`)
  - `core/reports.py` 세대 막기(지금 세대가 아니면 `_late(..., "STALE_EPOCH")`)
  - `ros/bridge_node.py` `list_open_trips` 서버, `tools/board_trips_stub.py`(`--open-trips` · `--list-delay` · `--list-reject` · `--list-no-reply` · `--list-wrong-epoch`)
  - contract 1.8: `reason_codes.late_report`, `robot_status: [BASKET_CHECK]`
- **확인할 것:** 이미 `dev`. ②~⑤ 리뷰에서는 `_hold_active`가 ④에서 바뀐 점(2-5 `_announce_old_holds`)만 다시 봅니다.

### 2-2. ② 주문 코어 + C-09a + C-02 = PR 1 (`feat/sprint6-c01-core` `cdea795`(12-11 16판) → `dev`, #63 병합 `c278e7f`, TT-99 · TT-78 · TT-93)

- **목적:** 주문 코어가 배정 닫힘을 알고, 목록으로 되살리고, 리셋하고, 떨어진 보류의 버튼을 처리한다. Pode 격리 처리 본문(C-02). fleet WARN 이상 사건을 `ReportEvent`로 브리지 알림에(C-09a, 같은 PR로 합침, 12-10 사용자 "fleet 담당 검토를 한 PR로").
- **근거:** recovery 설계 4-1 · 4-2 · 5-1 · 5-2, 계획 `plans/2026-12-10-sprint6-c01-core.md`("정한 것" 1 ~ 11), F-10 · F-35(정함), F-28 · F-29 · F-30(16판 제안), Q-17, Q-29(되살린 보류 `LATE_REPORT` 유지 한 줄). C-09a는 `specs/2026-12-10-sprint6-c09a-report-event-design.md`.
- **파일 · 함수:**
  - `fleet_core/common/commands.py`: `GATE_MODE` · `GATE_RECOVERY` · `GATE_MODE_SWITCH`, `DispatchGate` · `OpenTripIn` · `RecoverTrips` · `ResetOrders` · `BasketChecked`(모양 기준), `EventOut.trip_id`
  - `fleet_core/manager.py`: `set_dispatch_gate`(교통 층 + `orchestrator.on_dispatch_gate`), `recover_trips`(기록 → `validate.recover_problem` → `on_recover`, bool 반환), `reset_orders`, `has_revived_hold`, `on_order_board`(받아들였는지 bool 반환)
  - `fleet_core/orders/recovery.py` `OrderRecovery`: `on_recover` · `on_reset` · `has_revived_hold` · `on_basket_checked` · `_detached_command` · `_requeue_unknown` · `_detached_applied`, `_DetachedHold`, `_count`
  - `fleet_core/orders/orchestrator.py`: `_recovering` · `on_dispatch_gate` · `on_order_board`(`_revived` 유지) · `on_force_ship` · `on_trip_command` · `on_manual_ship`(복구 중 `NOT_READY`, 격리 Pode `ORDER_STATE`) · `on_report_applied`(먼저 `_detached_applied`) · `on_robot_removed` · `on_robot_isolated` · `_judge_isolated` · `_isolated_report` · `_on_late` · `bound_order_while_isolated` · `_waiting_orders` · `_match_calls`(닫히면 0으로 거둠)
  - `fleet_core/orders/validate.py` `recover_problem`, `fleet_core/orders/pseudocode.md`, `tools/replay.py`(`recover_trips` 기록의 `OpenTripIn` 되살림)
  - `fleet_manager/report_queue.py`: RECEIVED 보고의 답도 `take_applied`로(떨어진 보류 `requeue_trip` 승인), `EVENT` 칸(C-09a)
  - C-09a: `fleet_manager_node.py` `_queue_event`(WARN · ERROR와 `EVENT_REPORT_CODES`), `adapters.report_event_request`, `arm/jobs.py` `_event(trip_id)`, 브리지 `core/fleet_events.py` `apply_event`(`ALERT_CODES`만 알림 줄) · `ros/bridge_node.py` `_on_event`
- **커밋:** `da0fc14` · `05c6267`(설계 · 계획) → `7e25f56` 배정 열림 · `NOT_READY` → `b9e7ca6` 떨어진 보류 기록 · `uncertain` → `b6706dc` 버튼 · RECEIVED 승인 → `38d40f9` 되살리기 · 리셋 → `7b15f0f` · `0ec09cb` 격리(C-02) → `b36d924` · `e700065` 기록 · 재생 → `33f858b` L-08 시험 → `3bde247` 최종 리뷰 → C-09a(`74d3dc8` · `6386010` · `22dc417` · `0fef459` · `21420c8`, 합침 `164a051`) → `4253fa4`
- **확인할 것:**
  - 불변: 1-2의 2 · 3 · 4 · 5.
  - `on_recover`: `HELD` → `_detached` + `_revived`(사유 무관), 로봇 없는 `FILLING_PAUSE` → `_parked` + `_revived`, `RECEIVED` → 뺀 수만 `_carry_missing`, 그 밖 → `INPUT_REJECTED`(WARN). `board_ids - trips` → `_final`(F-1). 답을 기다리는(`pending`) 떨어진 보류는 덮어쓰지 않는다.
  - `on_reset`: `_holds` · `_detached` · `_revived` · `_parked` · `_final` · `_last_final` · `_carry_missing` · `_lost`를 비움. 로봇마다 `asked`가 비어 있지 않고 교환(`ASK_SWAP`)도 아니면 `ArmDropCmd`(`recovery.py` `drop = rec.asked not in ("", ASK_SWAP)`), 그 로봇과 `held` · `FILLING` 로봇에 `ArmResetCmd`(교환 고장 `swap_failed`도 지움). `FILLING` → `""`. `SWAPPING` · `basket` · `bound` · `outbound_goal` · `_manual` · `_board`는 둔다.
  - `_detached_command`: `requeue_trip`은 담은 수(+`uncertain`) 0일 때만, `force_ship` · `force_partial`은 1 이상일 때만. 그 밖 `ORDER_STATE`. `pending` 중 두 번째 버튼 `ORDER_STATE`.
  - `_detached_applied`: 되살린 보류는 `APPLIED` · `DUPLICATE`일 때만 풀고(빈 값 · `LATE_REPORT`면 `pending`만 지움), 치움 · 격리 보류는 어느 답이든 푼다. RECEIVED였으면 뺀 수를 `_carry_missing`으로.
  - 경계 사례: 주문판이 한 번 비어 와도 되살린 보류가 남는가(`on_order_board` keep), 격리 Pode에 늦은 담기 결과가 온 뒤 판단, 치움 뒤 격리(두 번 처리 없음), 이미 보류인 주문의 격리(사유만 `ROBOT_FAULT`).
  - 시험 파일: `pc/fleet_core/test/test_orders_gate.py` · `test_orders_recover.py` · `test_orders_detached.py` · `test_orders_isolated.py` · `test_orders_reset_arm.py` · `test_manager_recovery.py` · `test_input_reject.py` · `test_orders_force_ship_removed.py`, `pc/fleet_manager/test/test_report_queue.py` · `test_report_flush.py`, 브리지 `test_fleet_events.py`.
  - 명령: fleet_core 시험(3장). 기대: 모두 통과(12-11 전체 2412 passed, 5 xfailed).

### 2-3. ③ fleet 노드 RQ-F1 = PR 3 (`feat/sprint6-c01-fleet` `2a5af05` → ②, #64 병합 `fc712ae`, TT-100. 12-11 F-37 보완 포함, 2-7)

- **목적:** 켜질 때 배정을 닫고, `Hello` 뒤 주문판을 받아 `list_open_trips`를 부르고(다시 부르기 포함), 첫 위치를 기다려 되살리기 · 바구니 확인 대기를 건 뒤 배정을 연다. [다시 투입]을 두 길로 나눈다.
- **근거:** recovery 설계 5-5, 계획 `plans/2026-12-10-sprint6-c01-fleet.md`("빌더 판단" 1 ~ 11, "사용자에게 물은 것" 1 · 2), F-1 · F-11 · F-18(3차 회신의 `LOCALIZING` 덧붙임 포함) · F-34 · F-35(정함), F-26 · F-27(16판 제안).
- **파일 · 함수:**
  - `fleet_manager/open_trips.py`: `ListCaller`(`start` · `stop` · `on_board` · `due` · `expire` · `answer` · `_fail` · `waiting`), `ListAsk`, `Recovered`, `outside_rest_spot`
  - `fleet_manager/fleet_manager_node.py`: 생성자 `_gate = {GATE_MODE, GATE_RECOVERY}`, `_on_robot_state`(`_first_pose`: 운반 Pode의 첫 비 `LOCALIZING` 위치), `_on_order_board`(주문 코어가 받아들인 주문판만 `ListCaller.on_board`), `_report_answered`(첫 epoch에서 `ListCaller.start`), `_step_recovery`(틱마다 expire → due → `_try_finish_recovery` → `RECOVERY_WAIT` 로그), `_recovery_wait`, `_pose_missing`, `_try_finish_recovery`(첫 위치를 `startup_wait_s` 10초까지), `_list_answered`, `_finish_recovery`, `_on_reinstate`
  - `fleet_manager/adapters.py`: `list_open_trips_request` · `list_open_trips_answer` · `open_trips_in` · `board_ids`
  - `fleet_core/manager.py`: `reinstate`(두 길, 격리 길은 `traffic.reinstate`가 받은 뒤에만), `_reinstate_problem`(검사 순서: 모르는 로봇 → 값 → 락 풀림 → 되살린 보류 → 격리된 채 묶인 주문 → 격리 길 → 확인 대기 길), `set_basket_check`
  - 교통 층: `traffic/api.py`(`set_basket_check` · `basket_check_refusal` · `basket_check_moving`), `traffic/zone/robots.py`(`basket_check` 칸), `calls.py`(`eligible`에서 뺌), `health.py` `basket_check_refusal`(표시 없음 · 고장 · 통신 · 지도에 없음 · 움직임), `views.py`(`fault_reason`: 고장 · 통신 사유가 먼저, 없을 때만 `BASKET_CHECK`), `mission.py` `BASKET_CHECK`
  - `pc/service_bridge/service_bridge/tools/board_trips_stub.py`: 목록 파일에 로봇 · 사유 · 수량 칸, 파일이 없으면 마지막 주문판을 `RECEIVED` 목록으로(주문판 보기 전 `DB_ERROR`)
  - `pc/fleet_manager/README.md` "켜질 때의 재시작 복구"
- **커밋:** `784c787` 교통 층 표시 → `7685cde` [다시 투입] 두 길 → `c9443f5` `ListCaller` → `a36b744` adapters → `0b7a6d2` 노드 배선 → `5823bfb` 대역 → `91784cc` README → `8677c1c` · `0d50a95` · `d6fe823` · `d527ad5` 고침 → `51254f1` 주석 → `01c5571` · `ab67d3f` 시험 보완
- **확인할 것:**
  - 불변: 1-2의 1 · 2 · 7 · 8. 주문판을 한 번도 못 받았으면 요청을 보내지 않는다. 보낸 순간의 주문판이 그 요청에 묶인다.
  - 다시 부르기 간격: `min(report_retry_s * 2**step, report_retry_max_s) * _factor`(1 → 2 → 4 → 8 → 10초, ±20%). 3초(`REPORT_REPLY_LIMIT_S`) 넘김 · `accepted=false` · 보내기 예외 모두 실패로 셈. 서비스 서버가 안 보이면 실패로 세지 않는다. 옛 번호의 답은 버린다.
  - `INVALID_REQUEST`: ERROR 로그 + `RECOVERY_BLOCKED(cause=invalid_request)` 한 번, 같은 간격으로 계속 부름. 주문 코어 거절: `_recovery_rejected`, `RECOVERY_BLOCKED(cause=rejected ... open_trips=N)` 한 번, 다시 부르지 않음(fleet 재시작으로 풂). `RECOVERY_BLOCKED` 코드와 사건은 ⑤ 커밋 `5a117ad`에 있다(③ 브랜치에는 ERROR 로그만).
  - 확인 대기 대상: 되살린 `HELD`의 `robot_id`(운반 Pode일 때만, 빈 값은 조용히 건너뜀, 모르는 이름은 WARN 로그), 첫 위치 없음, 첫 위치가 자리 밖. 빈 목록이어도 자리 밖 Pode는 확인 대기.
  - [다시 투입] 경계: 움직이는 확인 대기 Pode → `NOT_STOPPED`, 지도에 아직 없음(보고 없음 · `LOCALIZING`뿐) → `NOT_READY`, 되살린 보류 남음(두 길 공통) → `ORDER_STATE`, 격리된 채 주문 묶임 → `ORDER_STATE`, 이미 치운 Pode는 확인 대기 표시가 남아도 격리 길의 까닭을 보임. 확인 대기 길은 길 · 목표 · 점유를 그대로 둔다.
  - **알려진 한계(R-10, 코드는 고치지 않음):** 교통 층 표시는 fleet 메모리에만 있어 재시작하면 사라집니다. 치움 → `OUT_OF_SERVICE`(`traffic/zone/health.py` `confirm_clear`가 `m.health.fault`에 씀), 주행 실패 · Pode ERROR 격리 → `ERROR`(`traffic/zone/base.py` `_fail`), 락 풀림 → 노드 `_released` dict와 `traffic/zone/calls.py` `set_lock_released`(`lock_released` 칸). 새 프로세스는 표시 없는 로봇 객체로 시작하고, `_finish_recovery`는 `set_basket_check`만 겁니다. 락 풀림은 `_observe_lock`이 "다시 켜진 로봇이 잠긴 채 시작"만 반영하고 Pode가 보고하는 `lock` 값으로 되살리지 않습니다. 예외: Pode가 계속 `ERROR`를 보고하면 지도에 오른 뒤 `traffic/zone/progress.py` `_fail_on_error`(`m.placed and not m.health.fault`)로 다시 격리. 그 Pode 이름이 붙은 HELD가 남았으면 되살린 보류로 확인 대기. 사람용 9장. **12-12 대처(사용자 결정 12-11):** 운영 절차로 막음. 치운 · 고장 난 Pode는 꺼 둔 채 재시작하고, `recovered epoch` 줄 뒤 바로 `/fleet/confirm_clear`로 다시 치움(12-11 (나)안). 꺼진 Pode가 있으면 `everyone_placed`가 거짓이라 교통 층이 돌지 않아 치우기 전에는 일을 받을 틈이 없고, `OUT_OF_SERVICE`는 `everyone_placed` 판정에서 빠져 치운 뒤 나머지가 움직임(F-38, 2-7). 처음 쓴 "꺼 둔 채 재시작만"은 fleet 전체를 멈추게 해 버림. 켜져 보고하는 Pode에는 쓰지 않음. 락은 `/fleet/set_lock`으로 다시 풂. 관리자 웹에는 [치움] · 락 버튼이 없음. 코드 수정(예: Pode가 보고하는 `lock` 값으로 락 풀림 되살리기, 운행 제외 표시 보존)은 fleet 담당과 정함. 사람용 8장 5번 · 10장.
  - 시험 파일: `pc/fleet_core/test/test_zone_basket_check.py` · `test_reinstate_paths.py`, `pc/fleet_manager/test/test_open_trips.py` · `test_node_recovery.py` · `test_node_recovery_stub.py`(대역 옵션별) · `test_adapters.py` · `test_node_wiring.py` · `test_mode_wiring.py` · `test_node_admin.py`.
  - 명령: fleet_core · fleet_manager 시험(3장). 기대: 모두 통과.

### 2-4. ⑤ 모드 전환 리셋 RQ-F7 + contract 1.9 = PR 4 (`feat/sprint6-c01-mode-reset` `3fc45da` → ③, #65 병합 `d9543e4`, TT-102. ③ 보완을 합침, 2-7)

- **목적:** `/system/mode`가 바뀌면 프로세스를 다시 켜지 않고 "켜진 직후"로 돌아가 ③ 길을 한 번 더 탄다. 끝 · 미완을 사건으로 알린다. 12-11 결정분(`RECOVERY_BLOCKED`, `MODE_SWITCHED` `ReportEvent`, `source` 주석)과 contract 1.9.
- **근거:** recovery 설계 5-6 · 4-4(7판) · 8장, 계획 `plans/2026-12-10-sprint6-c01-mode-reset.md`("빌더 판단" 1 ~ 8, 사용자 결정 둘), F-13 · F-20(정함), F-30 · F-31 · F-33(16판 제안), F-32(사용자 결정 12-11), 12-11 사용자 결정(모드 전환 때 자리 밖 Pode는 움직이던 것도 확인 대기 유지).
- **파일 · 함수:**
  - `fleet_manager/mode_switch.py` `ModeSwitch`: `on_central_state`(직전과 다른 값만 순번), `on_board`, `start`(대기열이 안 비었으면 `MODE_SWITCH_INCOMPLETE "report queue not empty"`), `resume`(30초 다시 셈), `on_recovered`, `central_ready`(이번 `SYNCING` = 시작 뒤 · 시작 5초 안쪽 · 시작 때 이미 `SYNCING` 가운데 가장 이른 것, 그 뒤 `RUNNING`, 그 뒤 주문판), `board_usable`, `check`(끝: 되살림 + 배정 열림 + 못 맞춘 로봇 없음 → `MODE_SWITCHED`, 30초 → `MODE_SWITCH_INCOMPLETE mode=… missing=…` 한 번). 상수 `SWITCH_LIMIT_S` 30 · `CENTRAL_LEAD_S` 5
  - `fleet_manager_node.py`: `_on_system_mode`(처음 값은 전환 아님), `_on_central_state`(늘 넣음), `_start_mode_switch`, `_reset_for_switch`(`recovery` 다시 걸기 → `core.reset_orders` → 새 `boot_id` · `ReportQueue.restart` · 기다리던 Hello 지움 → `ListCaller.stop` · 기다리던 목록 요청 지움 → 복구 상태 · `_first_pose` 지움 · `_pose_wait_from` 지금), `_step_mode_switch`, `_on_order_board`(전환 중이면 `board_usable`일 때만 목록에 묶음), `_finish_recovery`(`_switch.on_recovered`), `_recovery_blocked`, `_queue_event`(`EVENT_REPORT_CODES = (MODE_SWITCHED,)`), `RECOVERY_BLOCKED` 상수
  - `fleet_manager/report_queue.py`: `idle`(TRIP · ORDER만 봄), `restart`(epoch 비움, 새 Hello 칸, 기다리던 Hello 요청 번호 돌려줌, `report_n` 이어 셈)
  - `fleet_manager/mode_sync.py` `switch_gaps`(켜졌는데 못 맞춘 로봇 · 꺼진 로봇)
  - 대역: `board_trips_stub.py` `--no-mode` · `--switch-mode MODE:SECONDS`(여러 번) · `--fake-central-state` · `--central-lead` · `--central-sync` · `--central-stuck`, `central_plan` · `parse_switch`
  - 브리지: `core/fleet_events.py` `ALERT_CODES`에 `RECOVERY_BLOCKED`(INFO `MODE_SWITCHED`는 `SKIPPED`, 알림 없음), `core/mode_switch.py`(이 기록 시점(12-14)의 C-15 뼈대 주석, 7회차에 구현됨: 끝 판정은 `/bridge/report_event`로 받은 `MODE_SWITCHED`)
  - 웹 `common/words.js`: `RECOVERY_BLOCKED: "관제 재시작 뒤 배정 멈춤"`, `MODE_SWITCH_INCOMPLETE: "모드 전환 덜 끝남"`
  - contract 1.9: `contract.yaml`(`reason_codes.event`에 8개, `bridge_reply: [DB_ERROR, UNKNOWN_NODE]`), `ReportEvent.srv`(WARN 이상 + `MODE_SWITCHED`, `source` = `fleet_manager` · 로봇 이름 · `central`), `Hello.srv` · `ListOpenTrips.srv` · `TripCommand.srv`(`abort_trip`) · `RobotStatus.msg`(`fault_reason`) 주석. 명세 v0.19(이 줄기), `test_contract.py`
- **커밋:** `7ce8593` 대기열 idle · restart → `22f2f96` `ModeSwitch` → `2af5224` 노드 리셋 → `15168b4` 대역 → `dc0a5d9` · `b26162f` 최종 리뷰 · 재검토 → `123df0e` 주석 → `6eff835` · `c099655` 확인 대기 시험 → `5a117ad` `RECOVERY_BLOCKED` · `MODE_SWITCHED` `ReportEvent` → `538c948` contract 1.9
- **확인할 것:**
  - 불변: 리셋은 `ReportQueue.idle()`일 때만(아니면 `restart`가 남은 보고를 옛 epoch로 다시 보냄). `COMMAND` · `EVENT` 칸은 리셋 뒤에도 남아 새 epoch를 받은 뒤 나간다.
  - 리셋 직전 `Hello`의 늦은 답, 앞 전환의 목록 답은 버려진다(요청 번호).
  - 전환 중 주문판은 `central_ready`일 때만 `ListCaller`로 간다. 거절된 주문판은 이번 전환의 주문판이 아니다.
  - 리셋이 `_first_pose`를 지우므로 리셋 뒤 첫 보고로 다시 판정 → 움직이던 Pode도 자리 밖이면 확인 대기(12-11 결정 유지). 위치 없는 Pode는 리셋 뒤 10초 기다린 뒤 확인 대기.
  - 30초 안에 두 번 전환: 앞 전환의 30초 · 회복이 새 전환을 끝내지 않고, 새 epoch로 `MODE_SWITCHED` 하나.
  - `RECOVERY_BLOCKED`는 복구 라운드마다 한 번(`_recovery_blocked_sent`), `_reset_for_switch`가 지워 다음 전환에서 다시 낼 수 있다. 두 원인(`rejected` · `invalid_request`)이 이 표시 하나를 같이 써서, 한 라운드에 먼저 난 원인만 알림이 된다. 화면 글은 "관제 재시작 뒤"지만 모드 전환 뒤 복구에서도 난다.
  - 대기열 기다림에는 30초 한도가 없다: `ModeSwitch.check`가 `_waiting_queue`면 바로 `None`. TRIP · ORDER 보고가 계속 안 빠지면 배정이 닫힌 채 경고 하나만 남는다. 30초는 `resume` 때부터 다시 센다.
  - 이번 전환의 central 순환 기준 시각은 새 모드를 받은 때(`start`가 `_start_seq` · `_start_now`를 둠)이고, `resume`은 타이머만 다시 셈.
  - `mode_switch` 이유는 `_step_mode_switch`가 `_switch.recovered`인 다음 틱에 지운다(로봇이 새 모드를 다 맞추기 전). `mode`는 `_open_after_settle`로 최대 2초 뒤. 그래서 배정이 먼저 열리고 `MODE_SWITCHED`는 뒤에 난다(5장). `MODE_SWITCH_INCOMPLETE` 뒤에도 조건이 차면 `MODE_SWITCHED`가 난다.
  - `MODE_SWITCHED`는 INFO지만 `ReportEvent` 대기열에 들어가 받을 때까지 다시 보낸다. 브리지는 `accepted=true`(`SKIPPED`)로 받는다.
  - 시험 파일: `pc/fleet_manager/test/test_mode_switch.py` · `test_mode_switch_node.py` · `test_mode_sync.py` · `test_report_queue.py` · `test_report_flush.py` · `test_system_mode.py`, `pc/fleet_core/test/test_contract.py`, 브리지 `test_board_trips_stub.py` · `test_fleet_events.py`.
  - 명령: fleet_manager 시험 · contract 검사(3장). 기대: 모두 통과, contract 검사 심각 0.

### 2-5. ④ 관리자 화면 · 명령 = PR 2 (`feat/sprint6-c01-admin` `6747a7e` → `dev`, #66 병합 `2f6731b`, TT-101. 12-11 보완 `5297ff8` · `6747a7e` 포함, 2-7)

- **목적:** 떨어진 보류를 끝낼 관리 명령을 열고, 보류 직전 상태 · 되살림으로 버튼을 가르고, 확인 대기 Pode에 [다시 투입]을 보인다. 브리지 · 웹 · DB만 고친다.
- **근거:** recovery 설계 5-1 · 5-3 · 5-4 · 4-3 · 6판(`held_from` → DB 함수), 계획 `plans/2026-12-10-sprint6-c01-admin.md`("설계와 코드가 어긋나 정한 것" 1 ~ 8, "사용자에게 물을 것"), Q-04(직전 상태 = `status_history.from_status`), 12-10 사용자 확정(화면 안내문에서 내부 이름 빼기).
- **파일 · 함수:**
  - DB: `design/db/order_db_extra.sql` `trip_event_data(p_trip_id)`(`held_from`: `to_status='HELD' AND from_status IS DISTINCT FROM 'HELD'`인 마지막 줄의 `from_status`. `revived`: `HELD`이고 `report_epoch IS NOT NULL`이고 세션 `epoch`보다 작거나 `report_n = 0`), `fn_notify_change`가 이 함수를 부름. `admin_action.action` CHECK에 `REQUEUE_TRIP`. 마이그레이션 `design/db/migrate/2026-12-10-c01-trip-hold-view.sql` · `2026-12-10-admin-action-requeue-trip.sql`, `design/db/README.md`
  - 브리지: `core/hold_buttons.py` `HoldView.of` · `hold_buttons`, `core/admin_commands.py` `COMMANDS`(`force_ship` · `requeue_trip` · `reinstate`(`targets=PODES`)), `BASKETS`, 접수 때 `trip_event_data`로 5-1 표 밖 명령을 409 `ORDER_STATE`로 거절(잠그지 않음), 같은 요청 비교에 `basket`. `core/hello.py` `_announce_old_holds`(옛 세대 `HELD`마다 `trip_changed`). `core/snapshot.py` `TRIP_JSON_SQL = "trip_event_data(t.trip_id)"`. `ros/convert.py`(`Reinstate.Request`, 로봇 줄 `fault_reason`), `ros/command_sender.py`, `web/app.py`(`basket`은 `reinstate`에만 필수)
  - 웹: `admin/state.js` `holdButtons` · `reinstatable` · `reinstateBlockedByHold` · `confirmOf` · `sendPayload`(409 `ORDER_STATE` → 거절 표시), `admin/app.js`, `common/words.js`(`COMMAND_LABEL` · `CONFIRM_TEXT` · `REINSTATE_HOLD_LINE` · `BASKET_CHECK` → "바구니 확인 대기", 안내문 "fleet" → "로봇 관제"), `common/demo_scenes.js`(`recovery` 장면)
- **커밋:** `85de603`(설계 · 계획 합침) → `1933d32` DB 함수 → `b5f161f` Hello `trip_changed` → `3a9daff` 설계 6판 → `dba21c0` 명령 · CHECK → `b525a0b` DB README → `281f2a6` 접수 거절 → `1f0988d`(dev 합침) → `68b7ba5` `Reinstate`(basket) · `fault_reason` → `084fbf5` 웹 버튼 → `38fb0cf` 가짜 장면 → `e6ac08e` 최종 리뷰 → `b0ee215` 안내문 → `d9f4ae5` CI 시험 고침
- **확인할 것:**
  - 불변: 브리지 `hold_buttons`와 웹 `holdButtons`가 같은 표(사례 파일 공유). 떨어진 보류가 아니면 브리지는 검사하지 않고 fleet이 판단(IR-60).
  - `revived`가 바뀌는 순간(세대 오름)에 열린 화면이 갱신되는가: `Hello`의 `_announce_old_holds`. 이 `Hello`가 방금 보류한 건은 `(epoch, 0)`이라 빠지고 트리거가 사건을 낸다.
  - 보고 번호가 없는 보류(`report_epoch IS NULL`) · 세션 줄 없음 → `revived=false`.
  - `reinstate` 본문: `basket`이 없으면 400, `reinstate`가 아닌데 `basket`이 있으면 400.
  - 웹 [다시 투입] 대상: `kind=POD`이고 `OUT_OF_SERVICE`이거나 (`fault`가 없거나 `NONE`이고 `fault_reason=BASKET_CHECK`).
  - 마이그레이션 순서: `abort-trip` → `manual-ship` → `requeue-trip`(CHECK를 통째로 다시 만듦, 앞 둘을 뒤에 다시 돌리지 않음). `c01-trip-hold-view` 뒤에 `2026-12-09-c03-trip-notify.sql`을 다시 돌리지 않음.
  - 시험 파일: 브리지 `test_hold_buttons.py` · `test_admin_commands.py` · `test_command_sender.py` · `test_convert.py` · `test_snapshot_events.py` · `test_hello.py` · `test_web.py` · `test_bridge_node.py`, DB `design/db/tests/test_constraints.py` · `test_notify.py`, 웹 `web/static/test/admin.test.js` · `demo.test.js` · `words.test.js`.
  - 명령: 브리지 시험 · 화면 JS(3장). 기대: 모두 통과.

### 2-6. 시험 브랜치 `test/it-1212` (`7dccda4`)

- **목적:** 4차 연동 시험(12-12, TT-96)을 넷을 합친 코드로 한다. PR은 따로 올린다(12-11 사용자 결정).
- **만든 순서:** `b792555`(⑤ 줄기 = ② + ③ + ⑤ + C-09a + contract 1.9 합침) → `91f00be`(④ 합침) → `7dccda4`(④ CI 시험 고침 `d9f4ae5` 합침).
- **합칠 때 맞춘 것:** 명세 · 설계 검토 사항 판 번호(④ 줄기 명세 v0.18 · 검토 사항 v1.20, ⑤ 줄기 명세 v0.19 · 검토 사항 v1.21 → 시험 브랜치 명세 v0.20 · 검토 사항 v1.22).
- **`91f00be`(④ 합침)의 충돌 다섯 파일**(커밋 메시지 `# Conflicts:`): `docs/superpowers/specs/2026-11-18-order-db-design.md` · `docs/superpowers/specs/2026-12-10-sprint6-c01-recovery-design.md` · `docs/설계/설계_검토_사항.md` · `docs/설계/인터페이스_명세.md` · `pc/service_bridge/test/test_convert.py`. `test_convert.py`는 두 쪽 시험을 모두 둠(④의 `Reinstate` import · `fault_reason` 시험 + C-09a의 `ReportEvent` import · `test_event_in_copies_fields`). `7dccda4`는 ④의 `d9f4ae5`(importorskip)를 다시 합침.
- **두 줄기가 같이 고친 파일**(`origin/dev...feat/sprint6-c01-mode-reset`과 `origin/dev...feat/sprint6-c01-admin`의 교집합): 위 충돌 파일 넷(문서) + `docs/superpowers/plans/2026-12-10-sprint6-c01-{admin,core,fleet,mode-reset}.md`, `pc/service_bridge/README.md`, `pc/service_bridge/service_bridge/ros/convert.py`, `pc/service_bridge/service_bridge/web/static/common/words.js`, `pc/service_bridge/service_bridge/web/static/test/words.test.js`, `pc/service_bridge/test/test_convert.py`. 실제 PR 병합 때 뒤에 들어가는 쪽이 이 파일들을 맞춥니다(시험 브랜치의 해결을 참고).
- **확인할 것:** 3장 시험 전부. 사람용 10장 점검표.
- **12-11 보완 뒤:** ④ `5297ff8` 합침 `3323465`(설계 판 이력 줄 충돌, 두 쪽 줄 모두 둠), ③ F-37 합침 `2e3d92d`, ④ `6747a7e` 합침 `fcf5f46`, 버튼 이음매 시험 `dd9c754`, ⑤(② 16판 `cdea795` · ③ 설계 줄 `911ce05` · 알림 이음매 시험 `0a25f83` 포함) 합침 `9f1def6`(설계 · 명세 이력 줄 충돌, 두 쪽 줄 모두 둠).

### 2-7. 12-11 이음매 시험 · 메모리 상태 점검 · 보완

조각별 시험은 각 브랜치를 그 브랜치의 설계와만 대조해, 코드와 시험이 같은 잘못된 가정을 공유하면 통과했습니다(12-11에 찾은 버튼 · 거절 글 문제가 그 예). 그래서 부품이 맞물리는 곳을 시험으로 묶고, fleet 메모리에만 있는 상태를 전수 점검했습니다.

**이음매 시험 셋** (각각 한쪽을 일부러 틀리게 고쳐 실패하는지 확인함)

| 시험 | 위치 | 대조하는 것 | 일부러 틀린 값 |
|---|---|---|---|
| `pc/service_bridge/test/test_reject_reason_text.py` | ④ `6747a7e` | `fleet_core/common/commands.py`의 `REJECT_*` · `FORCE_*` 값 ⊆ contract `request_rejected` ⊆ 웹 `REJECT_REASON_TEXT` 열쇠 | `NOT_STOPPED` 글을 지움 → 실패 |
| `pc/fleet_core/test/test_contract.py` `test_every_bridge_alert_code_is_emitted_by_the_fleet_at_warn_or_above` | ⑤ (커밋은 이 문서와 같은 묶음) | 브리지 `ALERT_CODES` 코드마다 fleet 소스에 `"WARN"` · `"ERROR"` 수준으로 내는 곳이 있음(글자 그대로 또는 같은 값 상수, `SWAP_FAILED`는 `_CODES` · `failed_code`) | `COMM_LOST`를 INFO로 → 실패 |
| `pc/fleet_core/test/test_hold_buttons_seam.py` | `test/it-1212` `dd9c754`(②와 ④가 둘 다 있어야 돔). ② · ④ 병합 뒤 12-14 후속 PR(`test/c01-hold-buttons-seam`)로 `dev`에 옮김(내용 그대로) | 웹 버튼 사례 `hold_buttons_cases.json`의 떨어진 보류마다 (1) 보이는 버튼 가운데 주문 코어가 받는 것이 하나 이상, (2) 보이는 버튼마다 받히는 경우가 하나 이상. 치움 · 격리로 생긴 운반 중이 아니던 보류는 `uncertain` 0과 1을 모두 따짐 | 운반 중 0개 → [강제 출고 처리] 사례 → 실패 |

**메모리 상태 점검** (에이전트가 코드 읽기와 `FleetManager`를 직접 부른 재현으로 판정. 결과는 16판 F-36 ~ F-40)

| 점검 | 내용 | 처리 |
|---|---|---|
| A | 복구 중 · 확인 대기 Pode도 `tick_pick` → `_redirect`가 대기 자리로 보냄(재시작 0.6초 뒤 `MoveOrderCmd`) | **고침** ③ `258400e` `calls.py` `tick_pick`: `m.available and self._dispatch_open and not m.basket_check`일 때만 `_redirect`. 시험 5개 `test_zone_basket_check.py`(고치기 전 3개 실패 확인). F-37 |
| B | `everyone_placed`가 거짓이면 교통 층이 돌지 않음. 꺼진 Pode, 운반 중 재시작으로 길 가운데 선 Pode(`pode_fsm` heartbeat 1.5초 뒤 정지 → `placement.py` `PLACEMENT_CONFLICT`, W_X → O_X 지점의 73%) | 12-12 절차(꺼 둔 Pode는 재시작 직후 `confirm_clear`로 다시 치움 — 사용자 (나)안, 코어에서 치우기 전 goal 0개 · 치운 뒤 움직임 · 켠 뒤에도 운행 제외 확인. 길 가운데 선 Pode는 손으로 노드에 옮김). 코드는 F-38 |
| C | 모드 전환 `on_reset`이 `ReleaseCmd`를 내지 않아 작업대 `hold`가 남음 | F-39(주문 코어 후속) |
| D ~ J | 대기 자리의 찬 바구니, central 칸의 끝 보고, 충전 표시, `record` 덮어쓰기, 알림 반복, 번호 재시작, 청소 바퀴 | F-40 알려진 한계 |
| R-10 보충 | 락은 `RobotState.lock`으로 매 보고에 옴 | F-36 ①에 덧붙임 |

**그 밖의 12-11 보완**
- ④ `5297ff8`: 운반 중 0개 보류 → [접수됨으로 되돌림], 거절 사유 13개 화면 글, [강제 출고 처리] 창 문구, 설계 5-1 표(Q-04와 맞음).
- ④ `6747a7e`: `reinstateBlockedByHold`가 `t.revived`도 봄(사용자 (가)안, 검토 1차 R-08 해결) + 거절 사유 이음매 시험.
- ②: fleet 개발 요청 16판(사람용 · AI용) 커밋. F-26 ~ F-40.
- **확인할 것:** `test_zone_basket_check.py`의 새 시험 5개가 "배정 닫힘"과 "확인 대기"를 따로 다루는지, 배정이 닫힌 동안 이미 가던 Pode는 그대로 가는지(`_redirect`만 건너뜀). 서비스 정지(PAUSE)는 배정을 닫지 않으므로 빈 Pode를 대기 자리로 보내는 동작이 그대로인지.

## 3. 시험 명령과 결과

저장소(작업 사본) 뿌리에서 실행합니다.

```bash
# fleet_core
cd pc/fleet_core && python3 -m pytest -q -p no:cacheprovider

# fleet_manager (ROS 필요)
source /opt/ros/jazzy/setup.bash && source install/setup.bash && export ROS_DOMAIN_ID=77 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST && cd pc/fleet_manager && PYTHONPATH=$PWD/../fleet_core:$PWD/../service_bridge:$PWD:$PYTHONPATH python3 -m pytest -q -p no:cacheprovider

# 브리지 (ROS 없이)
PYTHONPATH=$PWD/pc/fleet_core:$PWD/pc/service_bridge python -m pytest pc/service_bridge/test -q -p no:cacheprovider

# 화면 JS
bash pc/service_bridge/service_bridge/web/static/test/run_headless.sh

# contract
python3 tools/ci/check_contract.py

# DB (시험용 PostgreSQL 필요. 브리지 명령의 pc/service_bridge/test에는 이 폴더가 들어가지 않음)
IFP_PG_DSN=service=ifp_test_admin ~/venv/iponic/bin/python -m pytest design/db/tests -q -p no:cacheprovider
```

- `install/setup.bash`는 `fleet_interfaces`(contract 1.9)를 다시 빌드한 작업 공간의 것이어야 합니다.
- 브리지 명령의 `python`은 브리지 의존성이 깔린 파이썬입니다. 이 PC의 일반 셸에는 `python`이 없어(12-11 문서 작성 중 확인) `~/venv/iponic/bin/python`으로 돌렸습니다(계획 문서도 이것을 씀). DB를 쓰는 시험(브리지 일부 · `design/db/tests`)은 환경 변수 `IFP_PG_DSN`(예 `service=ifp_test_admin`, 준비는 `tools/db/setup_db_secrets.sh`)을 읽습니다(`pc/service_bridge/test/conftest.py`, `design/db/tests/conftest.py`). 이 셸에는 설정돼 있었습니다.

| 시험 | 12-11 결과 (작업자 기록) | 문서 작성 중 다시 돌린 것 (`7dccda4`) |
|---|---|---|
| fleet_core | 2412 passed, 5 xfailed | 2412 passed, 5 xfailed (같음) |
| fleet_manager | 515 passed | 돌리지 않음 |
| 브리지 | 576 passed, 12 skipped (ROS 없이) / 697 passed (ROS) | ROS 없이 576 passed, 12 skipped (같음). ROS 켠 실행은 돌리지 않음 |
| 화면 JS | 158 | 돌리지 않음 |
| contract | — | 종료 코드 0, 심각 0 · 주의 6(모두 `pode/` 쪽 키 없는 토픽 이름, C-01과 무관) |
| DB `design/db/tests` | — | 159 passed (`test_constraints.py` · `test_notify.py` 포함 폴더 전체) |

12-11 보완 뒤(`test/it-1212` `9f1def6`, 이음매 시험 셋 포함):

| 시험 | 결과 |
|---|---|
| fleet_core | 2443 passed, 5 xfailed (버튼 이음매 25 · 알림 이음매 1 포함). ③ 단독 2408, ⑤ 단독 2413 |
| fleet_manager | 515 passed (`install`은 본 checkout의 빌드를 씀) |
| contract 대조 `tools/ci/check_contract.py` | 통과 |
| 브리지 (ROS 없이) | 580 passed, 12 skipped. ④ 단독 556 passed, 12 skipped |
| 화면 JS | 158 |

12-14 병합 뒤 `dev` `2f6731b` (CI `ros` 작업은 `ci-ros` 라벨이 있어야 돌아 #63 ~ #66에서 돌지 않았고, #64 · #65는 `dev`가 아닌 브랜치로 병합돼 CI가 돌지 않았습니다. 그래서 이 PC에서 `dev`를 따로 빌드해 도메인 71 · localhost만으로 돌렸습니다):

| 시험 | 결과 |
|---|---|
| CI(`2f6731b`) | changes · lint · pytest 통과, ros 건너뜀. pytest에서 fleet_core 2418 passed, 5 xfailed · 브리지(DB) 580 passed, 12 skipped · DB 159 passed |
| fleet_manager (`colcon test`) | 515 passed |
| fake_robots (`colcon test`) | 952 passed, 3 skipped |
| central (`colcon test`) | 41 passed |
| pode_fsm (`colcon test`) | 754개 중 1 failed, 6 skipped. 실패는 `test_ros_no_motion.py` `test_zone_goals_give_the_same_sequences_as_fake_pode`: 같은 Dock 목표에 실물 `no_motion`은 `IDLE → DOCKING → DOCKED`, 가짜 Pode는 `IDLE → DOCKING → IDLE`(결과 False). #61(`acaece9`)부터 가짜 Pode가 도크 앞 자리에서 마커를 보지 못하면 도킹을 실패로 끝내는데, 이 시험은 그 자리에 가지 않고 `dock_id="WORK"`를 보냄. 따로 세 번 돌려도 세 번 실패. #63 ~ #66은 `pode/` · `sim/`을 바꾸지 않음 |
| 버튼 이음매 (`dev`에 파일을 얹어) | 25 passed |
| 화면 JS (`node --test test/`) | 5개 파일 통과 |

### 3-1. 이 PC 예행 연습 (12-11, `test/it-1212` `d46f50d`)

- **구성:** 진짜 브리지(`service_bridge.main`, 웹 8097) + 새 시험 DB `ifp_c01_rehearsal_test`(`IPONIC_DB_DSN="service=ifp_test dbname=ifp_c01_rehearsal_test"`, `setup_db`) + `central` + `fakes.launch.py scenario:=real_three_orders fake_central:=false monitor:=false map_file:=v7` + `fleet_manager_node`를 따로(`use_sim_time:=true robots:=[pode1,pode2,pode3] map_file:=v7`). 도메인 79(`FLEET_LOCAL=1`). 작업 사본에서 `colcon build --symlink-install --packages-up-to fleet_manager central fake_robots iponic_bringup service_bridge`. 관리 명령은 `POST /api/admin/commands/{command}`(account 3 = ADMIN).
- **주의:** `pgrep -f service_bridge.main`은 tmux 서버(첫 창 명령줄)도 잡습니다. 브리지만 끄려면 `pgrep -f "^/home/ane/venv/iponic/bin/python -m service_bridge.main"`.

| 경우 | 결과 |
|---|---|
| 기동 | `RECOVERY_WAIT hello` → `list` → `recovered epoch 1: 0 open trips, basket check [], dispatch opens`. 주문 → `SHIPPED` |
| 담는 중 재시작 (4개 건, 1개 담음) | 브리지 `fleet 재시작: 진행 중 운반 건 1개를 보류`. `HELD` `held_from=FILLING` `FLEET_RESTART` `revived`. `basket check ['pode2', 'pode3']`(작업대 · 이동 중), P의 pode1 제외. pode3 W에 그대로(F-37). `force_ship` → 409 `ORDER_STATE` `allowed: [force_partial]`, `force_partial` → `PARTIAL`, `reinstate pode3 EMPTY` → P로. pode1 `DOCK_QUEUED WORK is busy` · `ZONE_WAIT 60 s for Q2`(Q2의 pode2가 확인 대기) → `reinstate pode2` 뒤 남은 건 pode1 `SHIPPED`. 멘토스 재고 20 → 17 = 담은 수 합 |
| 운반 중 재시작 | `PLACEMENT_CONFLICT no node near (1.65, 0.88)` 첫 보고 한 번 뒤 배치(가짜 Pode 위치 흔들림 0.03 m) → 전체 멈춤 없음, 새 주문 출고. 카드 `fault NONE` `BASKET_CHECK`("오류" 아님). `requeue_trip` 409 `allowed: [force_ship]`, 보류 남은 채 `reinstate` → `REJECTED ORDER_STATE`, `force_ship` → `SHIPPED`, `reinstate` 받음 |
| (나)안 | 켜진 Pode를 재시작 전 치울 때 `zone_ids: []` → `NOT_READY no zones listed while it holds ['HALL']`, `['HALL']`로 받음. pode1 프로세스 종료 → 재시작: `RECOVERY_WAIT pose ['pode1']` 7 s → `basket check ['pode1']`, `ROBOT_NOT_REPORTING`, 새 주문 20 s 배정 0 → `confirm_clear zone_ids: []` → `OUT_OF_SERVICE`, 출고. pode1 다시 켬(P-1) → `OUT_OF_SERVICE` 유지, 다른 Pode가 P-1로 가다 `BLOCKED_WAIT` → `REROUTE`. `reinstate` 격리 길 받음 |
| 시험 M줄 | Pode가 W로 출발할 때 브리지 끔(DB `RECEIVED`) → 3개 담아 출고대로 떠남 → fleet 끔 → 브리지 · fleet 켬: `1 open trips, basket check ['pode3']`(위치 밖), pode2가 다시 담아 `SHIPPED`, 마이구미 재고 담은 수만큼만 |
| 복구 중 `NOT_READY` | 가르지 못함(`reinstate`는 운행 제외가 아닌 Pode에도 `NOT_READY`) |

- **알림:** CLI `confirm_clear`마다 `LATE_COMMAND_RESULT`(WARN, 거절 포함), `use_sim_time`이라 stamp 1970.
- **확인 못 함:** F-38 전체 멈춤(이번엔 저절로 배치), 꺼진 동안 가짜 팔이 담기를 이어 갔는지(로그 없음).

## 4. 병합 때 주의

**12-14 결과:** 아래는 12-11에 세운 주의 사항이고 기록으로 둡니다. 실제로는 #65 → #64 → #63 → #66 순서로, 넷 모두 merge commit으로, #64 · #65의 기준을 `dev`로 옮기지 않고 앞 브랜치에 쌓인 채 합쳤습니다. #66 충돌은 `a5fcdfb`에서 손으로 풀었습니다(2번 규칙: 두 쪽 이력 줄을 모두 두고 ④ 줄을 뒤 번호로. 코드 충돌은 8번 목록의 `convert.py` · `words.js` · 시험).

1. **PR 순서 · 병합 방법:** ② #63 → `dev`, ③ #64 → ②, ⑤ #65 → ③, ④ #66 → `dev`. #63 · #64 · #65는 merge commit으로 합칩니다. squash로 합치면 ② 커밋이 `dev`의 조상이 아니게 되어, #64 기준을 `dev`로 옮길 때 표시 파일 26 → 67, `manager.py` · `board_trips_stub.py` · 복구 설계 충돌(12-11 교차 검토 재현). ③ · ⑤는 앞 PR이 병합되면 기준 브랜치를 `dev`로 바꾸고, 바꾸기 전에는 앞 브랜치를 지우지 않습니다. CI 트리거(`.github/workflows/ci.yml`)는 기준 변경을 보지 않으므로 Update branch나 `ci-ros` 라벨로 검사를 다시 돌립니다. #65는 contract라 인터페이스 담당 1명 확인.
   - **#66 충돌(12-11 재현):** ⑤ `3fc45da`에 ④ `6747a7e`를 합치면 다섯 파일 충돌: `docs/superpowers/specs/2026-11-18-order-db-design.md` · `docs/superpowers/specs/2026-12-10-sprint6-c01-recovery-design.md` · `docs/설계/설계_검토_사항.md` · `docs/설계/인터페이스_명세.md` · `pc/service_bridge/test/test_convert.py`. 판 머리 · 이력 줄과 `test_convert.py` import 한 줄뿐. 다섯 파일을 `9f1def6` 판으로 가져오면(`git checkout 9f1def6 -- ...`) 남는 차이는 `test/it-1212`에만 있는 것(안내 문서 둘 · 계획 둘 · `AGENTS.md` · `CLAUDE.md` 한 줄씩 · `test_hold_buttons_seam.py`)뿐이었습니다. `dev`가 그 사이 바뀌었으면 2번 규칙으로 손으로 풂.
2. **판 번호 겹침:** ② ~ ⑤ 줄기와 ④ 줄기가 같은 `dev`(명세 v0.17)에서 갈라져 각자 명세 · 설계 검토 사항 판을 올렸습니다. 나중에 병합하는 쪽이 판 번호와 이력 줄을 다시 매깁니다(시험 브랜치는 명세 v0.20 · 설계 검토 사항 v1.22로 맞춤). 머리 줄과 이력 두 줄을 함께 두는 방식은 최근 병합 커밋(`33b2ef0` 등)과 같게 합니다.
3. **DB 마이그레이션 둘(④):** `2026-12-10-admin-action-requeue-trip.sql` · `2026-12-10-c01-trip-hold-view.sql`. 배포 순서 DB → 브리지 → fleet. 새 DB는 `order_db_extra.sql`에 이미 들어 있습니다.
4. **④가 ②보다 먼저 `dev`에 들어가면:** 브리지가 `force_ship` · `requeue_trip` · `reinstate`(basket)를 보내도 ② 전의 fleet은 떨어진 보류를 모르고 `requeue_trip`을 "미구현"으로, 확인 대기 길 없는 `reinstate`로 처리합니다. `pc/service_bridge/README.md`는 "fleet은 C-01 PR 1(= ②) 포함"을 배포 조건으로 적었습니다.
5. **`fleet_interfaces` 다시 빌드:** contract 1.9는 `.srv` · `.msg` 주석이 바뀌었으므로 다시 빌드합니다(칸 · 타입은 그대로).
6. **CI pytest는 ROS 없이 돕니다:** 브리지 시험에서 `fleet_interfaces`를 파일 맨 위에서 import하지 않습니다. 필요한 시험 안에서 `pytest.importorskip`으로 가져옵니다(`d9f4ae5`가 `Reinstate` import를 이렇게 고침).
7. **`calls.py`:** ③이 `eligible`을 고칩니다. 박정욱 님 `feat/s7-dock-front`는 #61로 먼저 `dev`에 들어가 따로 맞출 것이 없다고 16판에 적혀 있습니다.
8. **두 줄기가 같이 고친 파일:** 2-6의 목록. ②③⑤와 ④ 가운데 뒤에 병합하는 PR이 충돌을 풉니다.

## 5. 설계와 코드가 다른 곳 (코드 기준)

| 설계 (recovery 설계 7판) | 코드 | 비고 |
|---|---|---|
| 5-6의 4번: 이번 전환의 `SYNCING` 뒤 `RUNNING`과 그 뒤 주문판은 "리셋 시작 전에 왔어도 씀" | `_reset_for_switch`가 `ListCaller.stop()`으로 보관한 주문판을 지워, 리셋 전에 온 주문판은 목록에 묶이지 않습니다. central이 `RUNNING` 동안 1초마다 다시 내므로 최대 1초 늦을 뿐이라고 코드 주석에 적힘 | 설계 문서와 다름(코드 주석이 밝힘) |
| 5-5의 5번: 배정을 열 때까지 위치가 없으면 확인 대기 | 목록을 받은 뒤에도 운반 Pode의 첫 위치를 켜진(리셋한) 지 `startup_wait_s`(10초)까지 기다리고, 그때 없는 Pode를 확인 대기로 둡니다 | 설계 문서와 다름(기다림이 더해짐) |
| 5-5의 6번: 격리 Pode는 "지금 길 그대로", 되살린 보류가 남았으면 거절 | 두 길 공통으로 되살린 보류 → `ORDER_STATE`, 격리된 채 주문이 묶였으면 → `ORDER_STATE`(F-35 ③), 격리 길에서 교통 층이 거절하면 → `NOT_READY` | 설계 문서와 다름(검사가 더해짐) |
| 5-1: 떨어진 보류를 `_holds`에 수량과 함께 | 따로 `_detached`(`_DetachedHold`)에 둡니다 | 계획 core "정한 것" 2 |
| 5-1 "풀리는 때": `APPLIED` · `DUPLICATE`면 풂, `LATE_REPORT`면 5-2의 6번 | 되살린 보류만 결과를 가리고, 치움 · 격리 보류는 어느 답이든 풉니다 | 설계가 치움 · 격리 보류의 답을 적지 않음 |
| 5-2의 3번: 리셋이 비우는 목록 | 설계 목록에 더해 `_lost`도 비웁니다 | 계획 core "정한 것" 4 |
| 5-6의 3번: 대기열 "비었음"에서 사건만 뺌 | `ReportQueue.idle`은 `TRIP` · `ORDER`만 보고 `HELLO` · `COMMAND` · `EVENT`를 세지 않습니다 | F-31과는 같음 |
| 5-6의 6번: `MODE_SWITCH_INCOMPLETE`의 `detail`에 빠진 것 | `mode=… missing=central,list,<로봇>,dispatch`. 대기열 멈춤은 `report queue not empty`만(모드 없음) | 계획 mode-reset 빌더 판단 4 |
| 5-5의 2번(1 · 2판): 다시 부르기에 ±20%가 없음 | `report_queue`와 같은 식으로 ±20%가 있습니다 | 5판에서 설계가 바로잡음 |
| ① 설계 5-1 · 4-4(1 ~ 6판): `/bridge/report_event`를 따로 부르지 않음 | `MODE_SWITCHED`(INFO)도 `ReportEvent`로 보냅니다 | 7판 · 12-11 결정으로 설계도 고침 |
| 5-6의 6번: 끝나면 `mode_switch` · `recovery`를 지우고 `MODE_SWITCHED` | 되살리기 직후 다음 틱에 `mode_switch`를 지우고(`_step_mode_switch`, 계획 mode-reset `_step_mode_switch` 항목의 "`_switch.recovered`이고 `GATE_MODE_SWITCH`면 지우고"), `mode`는 최대 2초 뒤. 로봇이 새 모드를 다 맞추기 전에 배정이 열리고 `MODE_SWITCHED`는 그 뒤 | 계획에 적힌 대로 구현. 설계 문서와 다름 |
| 설계 4-1 `BasketChecked`의 공개 입력 | 공개 입력 없이 `reinstate` 안에서 `orchestrator.on_basket_checked`를 부릅니다. 계획 fleet 빌더 판단 5는 "PR 1의 `basket_checked`는 부르는 곳이 없다"고 했지만 `manager.py`에서 `basket_checked` 공개 메서드는 찾지 못했습니다 | 6장 |

## 6. 확인 못 한 것

- fleet_manager 시험(515) · 화면 JS(158) · ROS를 켠 브리지 시험(697)은 이 문서를 쓰며 다시 돌리지 않았습니다. 3장 표의 값은 작업자 기록입니다.
- 코드 주석의 "Ruling F9 · F11 · F12 · M1 · M2 · R5"와 계획의 "최종 리뷰 I1 · I2 · M8 ~ M11"이 정의된 문서를 저장소에서 찾지 못했습니다(작업 중 검토 기록으로 보임). 뜻은 주석 문맥으로만 읽었습니다.
- 실물 Pode에서 대기 자리 판정(0.15 m)과 `LOCALIZING` 처리. 노드 시험과 대역으로만 확인됐습니다.
- `RECOVERY_BLOCKED`가 진짜 브리지 · DB 위에서 알림 줄로 뜨는지(노드 시험과 브리지 `test_fleet_events.py` 단위 시험만).
- (7회차 구현 사실, 12-16: 웹 `POST /api/admin/system_mode`가 전제(정지 · 막는 운반 건 0)를 확인하고 브리지 절차가 전환을 진행함) 진짜 central과의 모드 전환(이 기록 시점에는 C-15 전이라 하지 않음. 7회차 C-15 구현 뒤의 실물 확인은 12-17 예행).
- (해결 12-11, ④ `5297ff8`) `NOT_STOPPED` 등 요청 거절 사유가 웹 `REJECT_REASON_TEXT`에 없어 코드 그대로 보이던 것: 13개 모두 화면 글을 넣음. 같은 커밋에서 운반 중 0개 보류 버튼을 [접수됨으로 되돌림]으로(`core/hold_buttons.py` · `admin/state.js`, 사례 2개).
- (해결 12-11, ④ `6747a7e`) 웹 `reinstateBlockedByHold`가 되살린 보류가 아닌 `HELD` 건도 보던 것: 사용자 (가)안으로 화면을 fleet에 맞춤(검토 1차 R-08).
- 팔(Phody)이 fleet이 꺼진 뒤 · `PAUSED`가 풀린 뒤 옛 담기 goal을 이어 가는지(팔 코드가 이 저장소에 없음). F-37 수정 전 피해 크기가 여기에 달렸고, 사람용 10장에서 봅니다.
- 실물 도킹 자리가 지도 노드에서 0.15 m 안인지. 벗어나면 도크의 Pode가 배치 거절(F-38)로 갑니다.
- 메모리 상태 점검은 ROS 노드를 띄우지 않고 코어를 직접 부른 재현과 코드 읽기로 했습니다.

## 7. 남은 일과 Jira

| Jira | 일 | 코드 상태 (12-14) |
|---|---|---|
| TT-79 | C-01 상위 | 진행 |
| TT-98 | ① 브리지 | `dev` 병합 |
| TT-99 | ② 주문 코어 PR | #63 `dev` 병합 `c278e7f` |
| TT-78 | C-02 고장 입력(②에 포함) | #63으로 `dev` 병합 |
| TT-93 | C-09a fleet 사건 알림(②에 합침) | #63으로 `dev` 병합 |
| TT-100 | ③ fleet 노드 PR | #64(② 브랜치 `fc712ae`) → #63으로 `dev` |
| TT-102 | ⑤ 모드 전환 리셋 PR(contract 1.9 포함) | #65(③ 브랜치 `d9543e4`) → #64 · #63으로 `dev` |
| TT-101 | ④ 관리자 화면 PR | #66 `dev` 병합 `2f6731b` |
| TT-96 | 4차 연동 시험(12-12), `test/it-1212` · 12-14 Gazebo 보충 시험 | 보고서 `reports/스프린트_6회차/연동_테스트_보고서.md`(6회차 마무리 개정으로 `dev`에 넣음) |
| TT-103 | fleet `Report*` 통신 기록 줄(RQ-F9) | 미착수, 7회차로 넘김 |

그 밖에 열린 것:

- C-15: 브리지 · central 쪽 모드 전환 절차(이 기록 시점에는 `core/mode_switch.py`가 뼈대만, 웹 모드 전환 TT-42). 7회차로 넘김. **12-16 7회차에 구현 반영**(central 재진입, 웹 전환 · 브리지 절차, [시험 모드 설계](superpowers/specs/2026-12-16-sprint7-test-mode-design.md)). 실물 확인은 예행에서.
- Q-29: 끝 보고 `LATE_REPORT` 정리 방법(열림).
- F-22: 팔 ERROR 뒤 늦은 결과의 확인된 수(C-01 범위 밖).
- F-36(치움 · 격리 · 락 표시), F-38(지도에 못 오른 Pode가 fleet 전체를 멈춤), F-39(모드 전환 리셋 뒤 도크 붙잡기), F-40(그 밖 낮음): 12-12 뒤 fleet 담당과 정함. F-37은 ③에서 고쳐 리뷰 요청.
- 버튼 이음매 시험(`test_hold_buttons_seam.py`): 12-14 후속 PR(`test/c01-hold-buttons-seam`)로 옮김. 이 PR이 `dev`에 들어가면 끝납니다.
- `pode_fsm` `test_ros_no_motion.py` `test_zone_goals_give_the_same_sequences_as_fake_pode` 실패(3장 12-14 표). #61 뒤부터 실패, C-01과 무관. fleet 담당과 정함.
- 강제 입력의 웹 API(스웨거용)는 없음. 추가 여부 미정(12-11).
- fleet 개발 요청 문서와 로드맵에 PR별 상태를 적는 일(설계 6장 "각 PR이 들어갈 때"). 로드맵과 fleet 개발 요청 문서(17판) 모두 12-14 6회차 마무리 개정에서 적음.

## 검토 이력

| 판 | 날짜 | 내용 |
|---|---|---|
| v0.1 | 2026-12-11 | 처음 씀. `test/it-1212` `7dccda4` 코드 기준, 단계별 파일 · 함수 · 커밋 · 확인할 것, 시험 명령, 병합 주의, 설계와 다른 곳, 확인 못 한 것 |
| v0.2 | 2026-12-11 | 검토 1차 반영(R-01~R-25) |
| v0.3 | 2026-12-11 | 검토 2차(R-26 · R-27, 사람용만 고침). R-10 한계의 12-12 대처를 운영 절차로 정함(사용자 결정 12-11) |
| v0.4 | 2026-12-11 | ④ 보완 `5297ff8`(운반 중 0개 보류 버튼, 거절 사유 화면 글)을 확인 못 한 것 목록에서 해결로 옮김 |
| v0.5 | 2026-12-11 | 2-7 새 절(이음매 시험 셋, 메모리 상태 점검 A ~ J와 F-37 ~ F-40, F-37 고침 · R-08 해결 · 16판 커밋), 2-3 ~ 2-6 커밋 번호, 3장 12-11 보완 뒤 결과, 6장 · 7장 |
| v0.6 | 2026-12-11 | 4장 1번: 병합 방법(merge commit), CI 다시 돌리기, #66 충돌 다섯 파일과 푸는 법(재현 결과) |
| v0.7 | 2026-12-11 | 3-1 이 PC 예행 연습(구성 · 명령 · 결과 · 확인 못 함) |
| v0.8 | 2026-12-14 | ② ~ ⑤ 병합 반영. 머리: 기준 브랜치 `dev` `2f6731b`, 병합 PR · 커밋, 16판 위치. 2-2 ~ 2-5 제목에 병합 커밋, 4장 머리에 12-14 실제 병합 결과(12-11 주의는 기록으로 둠), 7장 코드 상태 칸 · 7회차로 넘긴 것 · 이음매 시험 후속 PR. 이어서 3장에 병합 뒤 `dev` 시험 결과(ROS 패키지 포함, `pode_fsm` 실패 1), 버튼 이음매 시험을 후속 PR `test/c01-hold-buttons-seam`로 옮김(2-7 표 · 7장) |
| v0.9 | 2026-12-16 | 7회차 C-15 구현 반영(문장만): 6장 전제 문단, 9장 첫 줄 한계, 4차 점검표 한 줄에 "구현됨, 실물 확인은 12-17 예행" 단서. 박정욱 님 검토 영역 문장이라 PR 리뷰에서 확인 요청 |
