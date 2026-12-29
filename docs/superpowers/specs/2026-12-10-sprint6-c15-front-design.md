# 스프린트 6 C-15 앞부분 설계: `v_close_blocking` · 남은 운반 건 함수 · 가짜 fleet 정지

- 상태: **승인 (2026-12-10 사용자).** 같은 날 사용자 결정 ① ~ ③을 반영함(7장)
- 근거: 마감 설계 `docs/superpowers/specs/2026-12-03-sprint5-closing-design.md`의 C-2 (가) · 8장 · 9-1 · 9-2 (9장은 2026-12-08 사용자 결정), `reports/스프린트_6회차/주문-운영-로드맵.md`의 C-15 행 · 4-2 줄 E · U-10 · U-12
- 기준: `feat/sprint6-order-manage` `0b333a7`
- 범위 밖: 웹 [모드 바꾸기] 버튼 · 창, 모드 바꾸기 요청 API(이름 열림: U-05 · 인터페이스 9장 F-15), central SYNCING 재진입, 새 세션 `Hello`, 마감(C-13), `fn_close_guard` 바꾸기 · `test_close.py:52` 뒤집기(7회차)

## 1. 의도

모드 전환은 마감처럼 "서비스 정지 → 진행 건이 끝나기를 기다림"으로 움직입니다(9-1). 그래서 기다림에 쓰는 세 가지를 지금 만들어 두고, 7회차 마감도 그대로 씁니다. 기존 트리거 · 뷰(`v_in_flight`)는 고치지 않습니다. 재배정 대기(로봇 없는 FILLING_PAUSE)는 모드 전환의 진행 건에서 뺍니다(U-12, 2026-12-08 정함). 마감에서 뺄지는 정하지 않았습니다(9-1). 그래서 공용 함수는 재배정 대기를 버리지 않고 표시만 합니다.

## 2. 고른 이름 · 자리

| 품 | 이름 · 자리 | 까닭 |
|---|---|---|
| DB 뷰 | `v_close_blocking`: `design/db/order_db_extra.sql`의 `v_in_flight` 바로 아래. 이미 있는 DB에는 `design/db/migrate/2026-12-10-c15-close-blocking.sql`(`CREATE OR REPLACE VIEW`, 두 번 돌려도 됨). 시험은 `design/db/tests/test_close_blocking.py` | 이름은 C-2 (가)에 이미 정해져 있습니다. 칼럼은 `v_in_flight`와 같게 둡니다(`trip_id, order_id, status, robot_id, placed_at`). 그러면 7회차 `fn_close_guard`는 뷰 이름만 바꾸면 됩니다 |
| 공용 함수 | `service_bridge/core/blocking.py`의 `blocking_trips(conn) -> list[BlockingTrip]`. `BlockingTrip(trip_id, order_id, status, robot_id, reason, reassign_wait)` | 뷰 하나에서 읽어 계산이 한 곳에 있습니다. `reason`은 HELD · FILLING_PAUSE일 때 마지막 이력 사유입니다. 화면의 `hold_reason` · `pause_reason`(`snapshot.TRIP_JSON_SQL`)과 같은 식입니다. 재배정 대기는 `reassign_wait`로 가립니다. 트랜잭션은 부르는 쪽이 엽니다(`stock.available`과 같은 꼴) |
| 가짜 fleet 정지 | `tools/fake_fleet.py`의 `TripInbox`(ROS 없는 줄)와 `FakeFleetNode._on_board`. 작업 모드는 central 주문판 `OrderBoard.run_mode`에서 읽습니다 | 진짜 fleet도 같은 칸을 읽습니다(`orchestrator.py` `service_paused`). 주문판이 `RUN`일 때만 새 운반 건을 묶습니다. `PAUSE` · 주문판 받기 전 · 그 밖의 값이면 묶지 않습니다. 묶은 건은 끝까지 보고합니다. 기다리는 동안 주문판에서 빠진 건(정지 중 취소)은 버립니다 |

- 함수는 "전환이 쓸 진행 건 수"를 따로 내지 않습니다. 부르는 쪽(C-15 나머지)이 `not reassign_wait`로 셉니다. **모드 전환은 U-12대로 재배정 대기를 진행 건에서 뺍니다(2026-12-10 사용자 확인).** 로드맵 4-4-2(조정 시 일정안)의 "이번 주 C-15 앞부분은 재배정 대기도 전환을 막음" 문장은 U-12로 대체되었고, 로드맵은 나중에 정리합니다(지금은 다른 작업이 그 파일을 맡고 있어 고치지 않음).
- 마감 409 `CLOSE_BLOCKED`의 `IN_FLIGHT{trip_ids}`는 `[b.trip_id for b in blocking_trips(conn)]`로 만듭니다(재배정 대기를 넣을지는 7회차에 정함).
- 가짜 fleet은 `assign_hold`(마감 배정 보류)를 보지 않습니다. 마감(C-13) 몫이고, 진짜 fleet의 처리도 확인하지 못했습니다(로드맵 C-13 행).

## 3. `RunModeSync.is_applied`가 "central이 정지 주문판을 냈다"까지 뜻하는지 (확인만)

- **결론: 뜻하지 않습니다.** `is_applied(boot_id, want)`는 "그 `boot_id`의 central이 `SetRunMode`를 `accepted=true`로 받았다"는 뜻입니다. central이 RUNNING일 때만 그 값으로 주문판을 이미 냈다고 볼 수 있습니다.
- central(`pc/central/central/central_node.py:116-134`): 단계와 상관없이 값을 받아 `_run_mode`에 바로 적습니다. 이 요청으로 RUNNING이 되면(`on_run_mode()`) 주문판을 내고, 이미 RUNNING이고 값이 바뀌었으면 응답 전에 주문판을 냅니다. `_publish`(`:223-226`)는 RUNNING이 아니면 아무것도 내지 않습니다. 1초 다시 내기(`_on_second`)도 같은 함수입니다. SYNCING에서 받은 값은 목록을 받아 RUNNING이 될 때 첫 주문판에 실립니다(`:201-207`).
- 브리지(`core/run_mode.py` `RunModeSync.next_send`, `ros/run_mode_sender.py`): central 상태가 `LOST`가 아니면 CONNECTING · SYNCING에도 보냅니다. central이 RUNNING이 되려면 작업 모드를 먼저 받아야 하기 때문입니다. 답이 `accepted`면 `(boot_id, want)`를 반영으로 적습니다.
- 그래서 "정지 주문판을 냈다"는 브리지에서 `is_applied(boot_id, "PAUSE")`와 같은 `boot_id`의 central 상태 `RUNNING`(`CentralWatch.view`)이 함께일 때입니다. SYNCING에서 반영된 동안에는 새 주문판이 없습니다. 그동안 fleet은 앞 주문판(앞 `boot_id`의 값일 수 있음)을 들고 있습니다. 그 사이 fleet이 어떻게 움직이는지는 확인하지 않았습니다. "주문판을 냈다"도 fleet이 받았다는 뜻은 아닙니다. fleet은 주문판에 답하지 않습니다.
- 쓰는 곳: 마감 C-1b의 `hold_acked_at`, 모드 전환의 "정지 반영됨" 조건 모두 위 두 조건을 함께 보는 쪽이 맞습니다. 정하는 것은 C-15 나머지 설계 · 7회차 마감 계획입니다. central은 고치지 않았습니다.

## 4. 9-1이 C-15 설계에 적으라고 한 두 가지: 절차 뼈대

2026-12-10 사용자 결정은 "절차만 만듭니다. 함수는 의사 코드(무엇을 한다)와 주석으로 기능을 안내합니다"입니다. 그래서 `pc/service_bridge/service_bridge/core/mode_switch.py`에 절차 뼈대를 둡니다.

- 함수 몸통은 모두 `NotImplementedError`이고, 아무 곳에서도 부르지 않습니다. 각 함수의 docstring이 의사 코드입니다. C-15 나머지에서 채웁니다.
- 이름은 브리지 안쪽 이름입니다. 모드 바꾸기 요청의 이름 · 경로는 U-05 · 인터페이스 9장 F-15로 열려 있어 만들지 않았습니다(모듈 머리 주석에 적음). 같은 전환을 가리는 방법은 fleet F-20(정함 2026-12-09, 박정욱 님 2차 회신 "제안대로")을 따릅니다. 전환 번호 칸 없이, 새 `/system/mode` 뒤 SYNCING을 거친 RUNNING을 이번 전환의 것으로 봅니다.

| 순서 | 함수 | 하는 일 (의사 코드 요약) |
|---|---|---|
| — | `current_switch()` · `SwitchState` | **① 전환 상태.** 마감 시작(C-13)은 이 값이 있으면 거절하고, 웹은 "전환 중" 표시와 [작업 시작] 끄기에 씁니다. 칸: 단계 · 전후 모드 · `run_mode_before` · 요청자 · 시작 시각. 둘 자리(브리지 안 · DB)는 C-15 나머지 구현 때 정합니다(DB면 9-4 DB 층 고침과 함께) |
| 1 | `begin_switch` | 검사(모드 값, 같은 모드, 이미 전환 중, `[마감 자리]` 마감 중이면 거절) → 전환 상태 · 기록 |
| 2 | `pause_for_switch` | 전환이 스스로 PAUSE를 겁니다(마감 C-1a (가)와 같은 꼴) |
| 3 | `switch_waiting` | `blocking_trips` 중 `not reassign_wait`가 비고, `is_applied(PAUSE)`와 같은 boot의 central RUNNING이 함께일 때 다음으로 갑니다(3장). 남은 건과 사유를 돌려주어 화면 "진행 주문 n건 대기"에 씁니다 |
| 4 | `entry_close_slot` | **② `[마감 자리]` 진입 마감.** 정상 → 시험 때 `TEST_ENTRY`(7회차). 6회차에는 거치지 않습니다 |
| 5 | `switch_database` | DB 풀을 바꾸고 `/system/mode`를 냅니다. central은 SYNCING으로 재진입하고, fleet은 리셋 뒤 새 `Hello`를 합니다(RQ-F7 2 · 3번). 새 DB의 시작 작업 모드는 C-15 나머지에서 확인합니다 |
| 6 | `exit_close_slot` | **② `[마감 자리]` 해제 마감.** 시험 → 정상 때 `OPS_RESUME`(7회차). 6회차에는 거치지 않습니다 |
| 7 | `switch_completed` | 이번 전환의 central RUNNING(F-20)과 fleet `MODE_SWITCHED`(detail의 `epoch`가 새 Hello 세대 번호와 같음)를 둘 다 받으면 완료입니다(RQ-F7 6번). `MODE_SWITCHED`는 `/bridge/report_event`로 받습니다(`/central/events`는 기록용이라 쓰지 않음, 사용자 결정 2026-12-11) |
| 8 | `finish_switch` | 전환 상태를 비웁니다. 작업은 재개하지 않고 관리자가 [작업 시작]을 누릅니다(RQ-F7 6번 · 9-2) |

시험 `test_mode_switch_skeleton.py`는 각 함수가 `NotImplementedError`를 내는지만 봅니다(아무도 모르게 쓰지 못하게).

## 5. 피한 열린 항목

| 항목 | 상태 | 피한 방법 |
|---|---|---|
| Q-14 수시 조정 막음 | 열림 | `v_in_flight` · `fn_ledger_before_insert`를 고치지 않음(C-2 (가)를 고른 까닭) |
| Q-29 `LATE_REPORT`로 남은 HELD 정리 | 열림 | 이번에는 그대로 둠(2026-12-10 사용자). 그런 HELD 건은 `blocking_trips`에 남아 전환 · 마감을 막습니다. C-15 나머지에서 그 건과 사유를 화면에 보여 주고, 정리 방법은 7회차 마감 전에 Q-29에서 정합니다 |
| Q-04 `FLEET_RESTART` 보류 버튼 기준 | 열림 | 사유를 보여 주기만 하고 버튼 · 조치는 만들지 않음 |
| Q-07 WS `data` 칸 | 일부 결정 | WS · 스냅샷에 칸을 더하지 않음 |
| U-05 · 인터페이스 9장 F-15 요청 이름 | 열림 | 요청 API를 만들지 않음. 절차 뼈대는 안쪽 이름만 씀. (fleet F-20 전환 식별은 12-09에 정함. 뼈대가 따름) |
| 마감에서 재배정 대기를 막을지 | 정하지 않음(9-1) | 함수가 `reassign_wait`로 가리기만 함 |

**남는 한계:** Q-29 건이나 손으로 정리하지 않은 HELD 건이 하나라도 있으면 전환은 끝나지 않습니다. C-15 나머지에서 그 건과 사유를 화면에 보여 주어 사람이 찾게 합니다. 정리 방법은 7회차 마감 전에 Q-29에서 정합니다.

## 6. 시험

- DB: `test_close_blocking.py` 여섯 개. 진행 다섯 상태만 들어감, 끝 상태는 빠짐, 시작된 나뉜 주문의 남은 접수 건은 빠짐(`v_in_flight`에는 남음), 재배정 대기는 남음, 칼럼이 `v_in_flight`와 같음, 마이그레이션을 두 번 돌려도 됨.
- 브리지 core: `test_blocking.py`. 실제 보고(`apply_report`)로 상태를 만들어 사유 · 재배정 대기 표시 · 순서를 봅니다.
- 가짜 fleet: `test_fake_fleet_pause.py`(`TripInbox` 단위 시험과 노드 시험: 묶은 건은 정지 중에도 끝까지, 새 건은 RUN에서만), `test_loop.py`에 한 바퀴 하나(DB `PAUSE` → 넘긴 건이 접수됨에 머묾 → `RUN` → 출고 완료).
- 절차 뼈대: `test_mode_switch_skeleton.py`(아홉 함수가 모두 `NotImplementedError`).

## 7. 사용자 결정 (2026-12-10)

1. 이 설계 메모를 승인함. 4장의 F-20은 열림이 아니라 12-09에 정함(fleet 개발 요청 사람용 23행 · 5-2 F-20). 열린 것은 U-05 · F-15뿐임.
2. 재배정 대기: U-12대로 모드 전환의 진행 건에서 뺌. 함수는 그대로 두고, 부르는 쪽이 `not reassign_wait`로 셈. 로드맵 4-4-2 문장은 U-12로 대체되었고 나중에 정리함.
3. Q-29로 남은 HELD 건: 이번에는 그대로 둠. C-15 나머지에서 화면에 그 건과 사유를 보여 주고, 정리 방법은 7회차 마감 전에 Q-29에서 정함.
4. 9-1의 두 가지(전환 상태 자리, 진입 · 해제 마감 자리): 절차만 만듦. 함수는 의사 코드와 주석으로 기능을 안내함(4장, `core/mode_switch.py`).
